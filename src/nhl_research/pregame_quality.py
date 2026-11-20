"""Independent quality audit for the historical pregame feature dataset.

Checks row identity and coverage against the source player-game CSV, verifies
current-game target labels, validates feature domains and window counts, and
enforces the documented date-based leakage boundary. This is an integrity
audit, not proof that historical post-game data existed pregame.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from .player_performance import GOALIE_STATS, SKATER_STATS, THRESHOLDS, WINDOWS, _load_games
from .pregame_features import CONTEXTS

IDENTITY_COLUMNS = {
    "game_id", "game_date", "season", "game_type", "player_id",
    "position_group", "team_abbrev", "opponent_abbrev", "venue",
    "prior_games_available", "opponent_prior_games_available",
    "venue_prior_games_available", "feature_cutoff_date_exclusive",
}


def _as_number(value: str, field: str, row_number: int, errors: list[str]) -> float | None:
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


def audit_pregame_features(
    features_csv: str | Path,
    input_csv: str | Path,
    metadata_path: str | Path | None = None,
) -> dict[str, Any]:
    """Audit a pregame feature CSV against its played player-game source."""
    feature_path = Path(features_csv)
    if not feature_path.is_file():
        raise FileNotFoundError(f"Pregame feature CSV not found: {feature_path}")
    source_rows = _load_games(input_csv, game_type_filter=2)
    source_by_key = {
        (str(row["game_id"]), str(row["player_id"])): row
        for row in source_rows
    }
    errors: list[str] = []
    warnings: list[str] = []
    seen: set[tuple[str, str]] = set()
    counts = Counter()
    row_count = 0
    latest_date: str | None = None

    with feature_path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        headers = set(reader.fieldnames or [])
        absent = sorted(IDENTITY_COLUMNS - headers)
        if absent:
            raise ValueError(f"Pregame feature CSV is missing required columns: {', '.join(absent)}")

        expected_columns = set()
        source_groups = {row["position_group"] for row in source_rows}
        applicable_groups = []
        if source_groups.intersection({"forwards", "defense"}):
            applicable_groups.append(SKATER_STATS)
        if "goalies" in source_groups:
            applicable_groups.append(GOALIE_STATS)
        for stats in applicable_groups:
            for context in CONTEXTS:
                for window in WINDOWS:
                    for stat in stats:
                        stem = f"{context}_{stat}_last{window}"
                        expected_columns.update({
                            f"{stem}_games", f"{stem}_avg", f"{stem}_stddev",
                            f"{stem}_threshold", f"{stem}_hit_rate",
                        })
            expected_columns.update(f"target_{stat}" for stat in stats)
        if "goalies" in source_groups:
            expected_columns.add("target_save_pctg")
        missing_columns = sorted(expected_columns - headers)
        if missing_columns:
            raise ValueError(
                "Pregame feature CSV is missing expected feature/target columns: "
                + ", ".join(missing_columns)
            )

        for row_number, row in enumerate(reader, start=2):
            row_count += 1
            game_id = (row.get("game_id") or "").strip()
            player_id = (row.get("player_id") or "").strip()
            key = (game_id, player_id)
            if not game_id or not player_id:
                errors.append(f"Row {row_number}: game_id and player_id are required.")
                continue
            if key in seen:
                errors.append(f"Row {row_number}: duplicate player-game feature key {key}.")
            seen.add(key)

            source = source_by_key.get(key)
            if source is None:
                errors.append(f"Row {row_number}: feature row {key} has no matching played source row.")
                continue

            for field in ("game_date", "season", "game_type", "position_group", "team_abbrev"):
                expected = str(source[field])
                if (row.get(field) or "").strip() != expected:
                    errors.append(
                        f"Row {row_number}: {field} does not match source for player-game {key}."
                    )
            expected_venue = source["team_side"]
            if (row.get("venue") or "").strip() != expected_venue:
                errors.append(f"Row {row_number}: venue does not match source for player-game {key}.")
            expected_opponent = source.get("opponent_abbrev") or ""
            if (row.get("opponent_abbrev") or "").strip() != expected_opponent:
                errors.append(f"Row {row_number}: opponent_abbrev does not match source for player-game {key}.")

            game_date = (row.get("game_date") or "").strip()
            try:
                date.fromisoformat(game_date)
            except ValueError:
                errors.append(f"Row {row_number}: game_date must be YYYY-MM-DD.")
            cutoff = (row.get("feature_cutoff_date_exclusive") or "").strip()
            if cutoff != game_date:
                errors.append(
                    f"Row {row_number}: exclusive feature cutoff must equal target game_date."
                )
            latest_date = max(latest_date or game_date, game_date)

            group = (row.get("position_group") or "").strip()
            stats = GOALIE_STATS if group == "goalies" else SKATER_STATS
            if group not in {"forwards", "defense", "goalies"}:
                errors.append(f"Row {row_number}: invalid position_group {group!r}.")

            available_counts: dict[str, int] = {}
            for context in CONTEXTS:
                field = "prior_games_available" if context == "overall" else f"{context}_prior_games_available"
                value = _as_number((row.get(field) or "").strip(), field, row_number, errors)
                if value is None or value < 0 or not value.is_integer():
                    errors.append(f"Row {row_number}: {field} must be a non-negative integer.")
                    available_counts[context] = 0
                else:
                    available_counts[context] = int(value)
            if available_counts["opponent"] > available_counts["overall"]:
                errors.append(f"Row {row_number}: opponent history exceeds overall history.")
            if available_counts["venue"] > available_counts["overall"]:
                errors.append(f"Row {row_number}: venue history exceeds overall history.")

            for context in CONTEXTS:
                for window in WINDOWS:
                    for stat in stats:
                        stem = f"{context}_{stat}_last{window}"
                        count_value = _as_number((row.get(f"{stem}_games") or "").strip(),
                                                 f"{stem}_games", row_number, errors)
                        if count_value is None or count_value < 0 or not count_value.is_integer():
                            errors.append(f"Row {row_number}: {stem}_games must be a non-negative integer.")
                            count_value = 0
                        max_available = min(window, available_counts[context])
                        if count_value > max_available:
                            errors.append(
                                f"Row {row_number}: {stem}_games exceeds its available history ({max_available})."
                            )
                        average = _as_number((row.get(f"{stem}_avg") or "").strip(),
                                             f"{stem}_avg", row_number, errors)
                        stddev = _as_number((row.get(f"{stem}_stddev") or "").strip(),
                                            f"{stem}_stddev", row_number, errors)
                        threshold = _as_number((row.get(f"{stem}_threshold") or "").strip(),
                                               f"{stem}_threshold", row_number, errors)
                        hit_rate = _as_number((row.get(f"{stem}_hit_rate") or "").strip(),
                                              f"{stem}_hit_rate", row_number, errors)
                        if count_value == 0 and (average is not None or stddev is not None or hit_rate is not None):
                            errors.append(f"Row {row_number}: {stem} has summary values without observations.")
                        if count_value > 0 and average is None:
                            errors.append(f"Row {row_number}: {stem} average is missing despite observations.")
                        if stddev is not None and stddev < 0:
                            errors.append(f"Row {row_number}: {stem} standard deviation cannot be negative.")
                        if hit_rate is not None and not 0 <= hit_rate <= 1:
                            errors.append(f"Row {row_number}: {stem} hit rate must be between 0 and 1.")
                        expected_threshold = THRESHOLDS.get(stat)
                        if expected_threshold is None and threshold is not None:
                            errors.append(f"Row {row_number}: {stem} has an unexpected threshold.")
                        elif expected_threshold is not None and threshold != float(expected_threshold):
                            errors.append(f"Row {row_number}: {stem} threshold does not match configuration.")

            for stat in SKATER_STATS + GOALIE_STATS:
                target = _as_number((row.get(f"target_{stat}") or "").strip(),
                                    f"target_{stat}", row_number, errors)
                applicable = stat in stats
                source_target = source["stats"].get(stat) if applicable else None
                if not applicable and target is not None:
                    errors.append(f"Row {row_number}: {stat} target is populated for the wrong position group.")
                elif applicable and source_target is None and target is not None:
                    errors.append(f"Row {row_number}: {stat} target should remain missing.")
                elif applicable and source_target is not None and (
                    target is None or not math.isclose(target, float(source_target), rel_tol=0.0, abs_tol=1e-9)
                ):
                    errors.append(f"Row {row_number}: target_{stat} does not match source outcome.")

            save_pctg = _as_number((row.get("target_save_pctg") or "").strip(),
                                   "target_save_pctg", row_number, errors)
            source_pctg = source["stats"].get("save_pctg") if group == "goalies" else None
            if group != "goalies" and save_pctg is not None:
                errors.append(f"Row {row_number}: target_save_pctg must be blank for skaters.")
            elif source_pctg is None and save_pctg is not None:
                errors.append(f"Row {row_number}: target_save_pctg should remain missing.")
            elif source_pctg is not None and (
                save_pctg is None or not math.isclose(save_pctg, float(source_pctg), rel_tol=0.0, abs_tol=1e-9)
            ):
                errors.append(f"Row {row_number}: target_save_pctg does not match source outcome.")

            counts[group] += 1

    missing_source = sorted(set(source_by_key) - seen)
    if missing_source:
        errors.append(f"{len(missing_source)} played source player-game rows are missing from the feature dataset.")
    if row_count == 0:
        errors.append("Pregame feature CSV contains no rows.")

    metadata: dict[str, Any] | None = None
    if metadata_path is not None:
        meta_path = Path(metadata_path)
        if not meta_path.is_file():
            errors.append(f"Pregame feature metadata file not found: {meta_path}")
        else:
            try:
                metadata = json.loads(meta_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                errors.append(f"Pregame feature metadata is unreadable: {exc}")
            if metadata is not None:
                if metadata.get("feature_rows") != row_count:
                    errors.append("Metadata feature_rows does not match audited CSV row count.")
                if metadata.get("betting_status") != "NO_BET":
                    errors.append("Metadata betting_status must remain NO_BET.")
                controls = metadata.get("leakage_controls", [])
                if not any("strictly earlier" in str(item) for item in controls):
                    errors.append("Metadata does not document the strictly-earlier-date leakage control.")
                if not any("same-date" in str(item).lower() for item in controls):
                    errors.append("Metadata does not document same-date exclusion.")

    report = {
        "features_csv": str(feature_path),
        "input_csv": str(input_csv),
        "rows_checked": row_count,
        "source_played_rows": len(source_rows),
        "unique_player_game_keys": len(seen),
        "latest_target_date": latest_date,
        "position_group_rows": dict(counts),
        "errors": errors,
        "warnings": warnings,
        "passed": not errors,
        "betting_status": "NO_BET",
        "audit_scope": [
            "Source row coverage and unique player-game identity",
            "Target-label equality against source post-game observations",
            "Feature value finiteness, window counts, and summary domains",
            "Date-based exclusive cutoff and documented same-date exclusion",
            "Position-specific target separation and missing-value preservation",
        ],
        "limitations": [
            "This audit cannot establish that historical lineup, injury, odds, or market information was available pregame.",
            "The exclusive cutoff is date-based; same-day games are conservatively excluded.",
            "A passed integrity audit is not predictive validation and does not authorize betting.",
        ],
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit the historical NHL pregame feature dataset.")
    parser.add_argument("--input", default="data/processed/pregame_features.csv",
                        help="Pregame feature CSV.")
    parser.add_argument("--source", default="data/processed/player_games.csv",
                        help="Played player-game source CSV.")
    parser.add_argument("--metadata", default="data/processed/pregame_features_report.json")
    parser.add_argument("--report", default="data/processed/pregame_features_quality.json")
    args = parser.parse_args()
    report = audit_pregame_features(args.input, args.source, args.metadata)
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("Pregame feature quality audit " + ("PASSED." if report["passed"] else "FAILED."))
    print(f"rows_checked: {report['rows_checked']}")
    print(f"source_played_rows: {report['source_played_rows']}")
    print(f"unique_player_game_keys: {report['unique_player_game_keys']}")
    print(f"errors: {len(report['errors'])}")
    print(f"warnings: {len(report['warnings'])}")
    for item in report["errors"]:
        print(f"ERROR: {item}")
    print(f"Report: {args.report}")
    print("Betting status: NO_BET")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
