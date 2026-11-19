"""Conditional quality checks for the normalized NHL player-game CSV."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

REQUIRED_COLUMNS = {
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position_group", "played", "goals", "assists",
    "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus", "toi",
    "saves", "saves_method", "shots_against", "save_pctg", "goals_against",
}
COUNT_FIELDS = (
    "goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots",
    "saves", "shots_against", "goals_against",
)
SIGNED_FIELDS = ("plus_minus",)
PERCENT_FIELDS = ("save_pctg",)
TOI_PATTERN = re.compile(r"^(?:\d+:)?\d{1,3}:[0-5]\d$")


def _integer(value: str, field: str, row_number: int, errors: list[str]) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        errors.append(f"Row {row_number}: {field} must be an integer; got {value!r}.")
        return None


def _optional_number(value: str, field: str, row_number: int, errors: list[str]) -> float | None:
    if value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        errors.append(f"Row {row_number}: {field} must be numeric; got {value!r}.")
        return None
    if not math.isfinite(number):
        errors.append(f"Row {row_number}: {field} must be finite.")
        return None
    return number


def _toi_seconds(value: str) -> int | None:
    if not TOI_PATTERN.fullmatch(value):
        return None
    parts = [int(part) for part in value.split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def audit_player_games(csv_path: str | Path) -> dict[str, Any]:
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Player-game CSV not found: {path}")

    errors: list[str] = []
    warnings: list[str] = []
    missing = Counter()
    applicable_missing = Counter()
    games: dict[str, dict[str, Any]] = {}
    seen_players: set[tuple[str, str]] = set()
    row_count = 0

    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        headers = set(reader.fieldnames or [])
        absent = sorted(REQUIRED_COLUMNS - headers)
        if absent:
            raise ValueError(f"CSV is missing required columns: {', '.join(absent)}")

        for row_number, row in enumerate(reader, start=2):
            row_count += 1
            game_id = (row.get("game_id") or "").strip()
            player_id = (row.get("player_id") or "").strip()
            if not game_id or not player_id:
                errors.append(f"Row {row_number}: game_id and player_id are required.")
                continue

            gid = _integer(game_id, "game_id", row_number, errors)
            pid = _integer(player_id, "player_id", row_number, errors)
            if gid is not None and gid <= 0:
                errors.append(f"Row {row_number}: game_id must be positive.")
            if pid is not None and pid <= 0:
                errors.append(f"Row {row_number}: player_id must be positive.")

            key = (game_id, player_id)
            if key in seen_players:
                errors.append(f"Row {row_number}: duplicate player-game record {key}.")
            seen_players.add(key)

            side = (row.get("team_side") or "").strip()
            abbrev = (row.get("team_abbrev") or "").strip()
            group = (row.get("position_group") or "").strip()
            if side not in {"home", "away"}:
                errors.append(f"Row {row_number}: team_side must be home or away.")
            if not abbrev:
                errors.append(f"Row {row_number}: team_abbrev is required.")
            if not (row.get("player_name") or "").strip():
                warnings.append(f"Row {row_number}: player_name is missing.")
            if group not in {"forwards", "defense", "goalies"}:
                errors.append(f"Row {row_number}: invalid position_group.")

            played_text = (row.get("played") or "").strip().lower()
            if played_text not in {"true", "false"}:
                errors.append(f"Row {row_number}: played must be true or false.")
            played = played_text == "true"

            game_date = (row.get("game_date") or "").strip()
            try:
                date.fromisoformat(game_date)
            except ValueError:
                errors.append(f"Row {row_number}: game_date must be YYYY-MM-DD.")
            season = _integer((row.get("season") or "").strip(), "season", row_number, errors)
            game_type = _integer((row.get("game_type") or "").strip(), "game_type", row_number, errors)
            if season is not None and season <= 0:
                errors.append(f"Row {row_number}: season must be positive.")
            if game_type is not None and game_type <= 0:
                errors.append(f"Row {row_number}: game_type must be positive.")

            metadata = (game_date, season, game_type)
            if game_id not in games:
                games[game_id] = {"metadata": metadata, "teams": defaultdict(set), "rows": 0}
            game = games[game_id]
            game["rows"] += 1
            if game["metadata"] != metadata:
                errors.append(f"Row {row_number}: inconsistent date/season/game type for game {game_id}.")
            if side in {"home", "away"} and abbrev:
                game["teams"][side].add(abbrev)

            numeric: dict[str, float | None] = {}
            for field in COUNT_FIELDS + SIGNED_FIELDS + PERCENT_FIELDS:
                value = (row.get(field) or "").strip()
                number = _optional_number(value, field, row_number, errors)
                numeric[field] = number
                if value == "":
                    missing[field] += 1
                    relevant = (
                        field in {"goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus"}
                        and group in {"forwards", "defense"}
                    ) or (field in {"saves", "shots_against", "save_pctg", "goals_against"} and group == "goalies" and played)
                    if relevant:
                        applicable_missing[field] += 1
                elif number is not None and field in COUNT_FIELDS:
                    if number < 0 or not number.is_integer():
                        errors.append(f"Row {row_number}: {field} must be a non-negative whole number.")
                elif number is not None and field in PERCENT_FIELDS and not 0 <= number <= 1:
                    errors.append(f"Row {row_number}: {field} must be between 0 and 1.")

            if numeric["goals"] is not None and numeric["assists"] is not None and numeric["points"] is not None:
                if numeric["points"] != numeric["goals"] + numeric["assists"]:
                    errors.append(f"Row {row_number}: points must equal goals + assists.")
            if numeric["goals"] is not None and numeric["shots_on_goal"] is not None:
                if numeric["goals"] > numeric["shots_on_goal"]:
                    warnings.append(
                        f"Row {row_number}: goals ({numeric['goals']:g}) exceed shots_on_goal "
                        f"({numeric['shots_on_goal']:g}); preserve source values and review scoring event."
                    )

            toi = (row.get("toi") or "").strip()
            if toi:
                if not TOI_PATTERN.fullmatch(toi):
                    errors.append(f"Row {row_number}: toi must use MM:SS or H:MM:SS.")
                elif played and _toi_seconds(toi) == 0:
                    errors.append(f"Row {row_number}: played=true but toi is zero.")
                elif not played and _toi_seconds(toi) not in {None, 0}:
                    errors.append(f"Row {row_number}: played=false but toi is greater than zero.")
            elif played:
                errors.append(f"Row {row_number}: played=true requires a recorded toi.")
            else:
                missing["toi"] += 1

            saves_method = (row.get("saves_method") or "").strip()
            if group == "goalies" and played:
                if saves_method not in {"source", "derived"}:
                    errors.append(f"Row {row_number}: a playing goalie must have saves_method source or derived.")
                if numeric["shots_against"] is None or numeric["goals_against"] is None:
                    errors.append(f"Row {row_number}: a playing goalie requires shots_against and goals_against.")
                if numeric["saves"] is None:
                    errors.append(f"Row {row_number}: a playing goalie requires saves.")
                if (
                    numeric["saves"] is not None
                    and numeric["shots_against"] is not None
                    and numeric["saves"] > numeric["shots_against"]
                ):
                    errors.append(f"Row {row_number}: saves cannot exceed shots_against.")
                if numeric["saves"] is not None and numeric["shots_against"] is not None:
                    if numeric["shots_against"] > 0 and numeric["save_pctg"] is not None:
                        calculated_pctg = numeric["saves"] / numeric["shots_against"]
                        if not math.isclose(numeric["save_pctg"], calculated_pctg, rel_tol=0.0, abs_tol=0.00001):
                            errors.append(
                                f"Row {row_number}: save_pctg must agree with saves / shots_against "
                                f"(source {numeric['save_pctg']:g}, calculated {calculated_pctg:g})."
                            )
                    elif numeric["shots_against"] == 0 and numeric["saves"] != 0:
                        errors.append(f"Row {row_number}: zero shots_against requires zero saves.")
                if (
                    saves_method == "derived"
                    and numeric["saves"] is not None
                    and numeric["shots_against"] is not None
                    and numeric["goals_against"] is not None
                ):
                    expected_saves = numeric["shots_against"] - numeric["goals_against"]
                    if numeric["saves"] != expected_saves:
                        errors.append(
                            f"Row {row_number}: derived saves must equal shots_against - goals_against."
                        )
                elif (
                    saves_method == "source"
                    and numeric["saves"] is not None
                    and numeric["shots_against"] is not None
                    and numeric["goals_against"] is not None
                ):
                    expected_saves = numeric["shots_against"] - numeric["goals_against"]
                    if numeric["saves"] != expected_saves:
                        difference = numeric["saves"] - expected_saves
                        warnings.append(
                            f"Row {row_number}: source goalie stats do not reconcile by "
                            f"{difference:g} (saves vs shots_against - goals_against); "
                            f"source values preserved for review."
                        )
            else:
                if saves_method != "not_applicable":
                    errors.append(f"Row {row_number}: saves_method must be not_applicable for non-playing goalies and skaters.")
                if group != "goalies" and any(numeric[field] is not None for field in ("saves", "shots_against", "save_pctg", "goals_against")):
                    errors.append(f"Row {row_number}: skater rows must not contain goalie-only statistics.")

    if row_count == 0:
        errors.append("CSV contains no player-game rows.")

    for game_id, game in sorted(games.items()):
        teams = game["teams"]
        if set(teams) != {"home", "away"}:
            errors.append(f"Game {game_id}: both home and away teams must be represented.")
        elif len(teams["home"]) != 1 or len(teams["away"]) != 1:
            errors.append(f"Game {game_id}: each side must have exactly one team abbreviation.")
        elif teams["home"] == teams["away"]:
            errors.append(f"Game {game_id}: home and away team abbreviations must differ.")

    for field, count in applicable_missing.items():
        if count:
            warnings.append(f"{field}: {count} applicable player rows are blank.")
    if missing["toi"]:
        warnings.append(f"toi: {missing['toi']} non-playing rows have no recorded time on ice.")

    report = {
        "csv_path": str(path),
        "rows_checked": row_count,
        "unique_games": len(games),
        "unique_player_game_keys": len(seen_players),
        "errors": errors,
        "warnings": warnings,
        "missing_values_by_field": {field: missing[field] for field in COUNT_FIELDS + SIGNED_FIELDS + PERCENT_FIELDS + ("toi",)},
        "applicable_missing_values_by_field": dict(applicable_missing),
        "passed": not errors,
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit the normalized NHL player-game dataset.")
    parser.add_argument("--input", default="data/processed/player_games.csv")
    parser.add_argument("--report", default="data/processed/player_games_quality.json")
    args = parser.parse_args()
    report = audit_player_games(args.input)
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("Player-game quality audit " + ("PASSED." if report["passed"] else "FAILED."))
    print(f"rows_checked: {report['rows_checked']}")
    print(f"unique_games: {report['unique_games']}")
    print(f"errors: {len(report['errors'])}")
    print(f"warnings: {len(report['warnings'])}")
    for item in report["errors"]:
        print(f"ERROR: {item}")
    for item in report["warnings"]:
        print(f"WARNING: {item}")
    print(f"Report: {args.report}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
