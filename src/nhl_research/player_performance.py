"""Descriptive NHL player profiles, recent form, venue splits, and threshold rates.

These outputs are descriptive summaries only. They are not probabilities of future
outcomes and must not be interpreted as betting recommendations.
"""
from __future__ import annotations
import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

SKATER_STATS = ("goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus")
GOALIE_STATS = ("saves", "shots_against", "goals_against")
WINDOWS = (5, 10, 20)
# Minimum observed games before a recent-window rate is marked sample-eligible.
# These are reporting safeguards, not statistically validated cutoffs.
MIN_WINDOW_SAMPLES = {5: 4, 10: 8, 20: 16}
MIN_OPPONENT_GAMES = 5
THRESHOLDS = {"goals": 1, "points": 1, "shots_on_goal": 2, "hits": 2, "blocked_shots": 1, "saves": 25}
REQUIRED = {
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position_group", "played", "toi", *SKATER_STATS,
    *GOALIE_STATS, "save_pctg",
}


def _number(value: str, field: str, row_number: int) -> float | None:
    if value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Row {row_number}: {field} must be numeric.") from exc
    if not math.isfinite(result):
        raise ValueError(f"Row {row_number}: {field} must be finite.")
    return result


def _toi_seconds(value: str, row_number: int) -> int | None:
    if not value:
        return None
    parts = value.split(":")
    try:
        nums = [int(part) for part in parts]
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: invalid toi {value!r}.") from exc
    if len(nums) == 2 and nums[0] >= 0 and 0 <= nums[1] <= 59:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3 and nums[0] >= 0 and 0 <= nums[1] <= 59 and 0 <= nums[2] <= 59:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    raise ValueError(f"Row {row_number}: invalid toi {value!r}.")


def _load_games(csv_path: str | Path, game_type_filter: int | None = 2) -> list[dict[str, Any]]:
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Player-game CSV not found: {path}")
    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        absent = sorted(REQUIRED - set(reader.fieldnames or []))
        if absent:
            raise ValueError(f"Player-game CSV is missing required columns: {', '.join(absent)}")
        rows: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for row_number, source in enumerate(reader, start=2):
            if source["played"].strip().lower() != "true":
                continue
            key = (source["game_id"].strip(), source["player_id"].strip())
            if key in seen:
                raise ValueError(f"Row {row_number}: duplicate player-game record {key}.")
            seen.add(key)
            try:
                game_date = date.fromisoformat(source["game_date"])
                season, game_type = int(source["season"]), int(source["game_type"])
                player_id, game_id = int(source["player_id"]), int(source["game_id"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Row {row_number}: invalid date or identifier.") from exc
            if game_type_filter is not None and game_type != game_type_filter:
                continue
            group = source["position_group"].strip()
            if group not in {"forwards", "defense", "goalies"}:
                raise ValueError(f"Row {row_number}: invalid position_group {group!r}.")
            stats = {}
            fields = SKATER_STATS if group in {"forwards", "defense"} else GOALIE_STATS
            for field in fields:
                stats[field] = _number((source.get(field) or "").strip(), field, row_number)
            stats["toi_seconds"] = _toi_seconds((source.get("toi") or "").strip(), row_number)
            if group == "goalies":
                stats["save_pctg"] = _number((source.get("save_pctg") or "").strip(), "save_pctg", row_number)
            rows.append({
                "game_id": game_id, "game_date": game_date.isoformat(), "season": season,
                "game_type": game_type, "team_side": source["team_side"].strip(),
                "team_abbrev": source["team_abbrev"].strip(), "player_id": player_id,
                "player_name": source["player_name"].strip(), "position_group": group, "stats": stats,
            })
    # Infer each player's opponent from the two team abbreviations represented in
    # that game's played-player rows. Games without exactly two teams are retained
    # for other reports but excluded from opponent splits and counted in metadata.
    teams_by_game: dict[int, set[str]] = defaultdict(set)
    for row in rows:
        if row["team_abbrev"]:
            teams_by_game[row["game_id"]].add(row["team_abbrev"])
    for row in rows:
        teams = teams_by_game[row["game_id"]]
        if len(teams) == 2 and row["team_abbrev"] in teams:
            row["opponent_abbrev"] = next(team for team in teams if team != row["team_abbrev"])
        elif len(teams) > 2:
            raise ValueError(
                f"Game {row['game_id']} has {len(teams)} distinct team abbreviations; "
                "cannot safely infer opponent."
            )
        else:
            row["opponent_abbrev"] = None
    return rows


def _stat_fields(group: str) -> tuple[str, ...]:
    return SKATER_STATS if group in {"forwards", "defense"} else GOALIE_STATS


def _summary(rows: list[dict[str, Any]], group: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in _stat_fields(group):
        values = [row["stats"].get(field) for row in rows if row["stats"].get(field) is not None]
        result[f"stat_games_{field}"] = len(values)
        result[f"avg_{field}"] = sum(values) / len(values) if values else None
        result[f"total_{field}"] = sum(values) if values else None
        if field in THRESHOLDS:
            threshold = THRESHOLDS[field]
            result[f"hit_rate_{field}_{threshold}plus"] = (
                sum(value >= threshold for value in values) / len(values) if values else None
            )
    toi = [row["stats"]["toi_seconds"] for row in rows if row["stats"]["toi_seconds"] is not None]
    result["stat_games_toi"] = len(toi)
    result["avg_toi_seconds"] = sum(toi) / len(toi) if toi else None
    result["total_toi_seconds"] = sum(toi) if toi else None
    if group == "goalies":
        saves = [row["stats"].get("saves") for row in rows if row["stats"].get("saves") is not None]
        shots = [row["stats"].get("shots_against") for row in rows if row["stats"].get("shots_against") is not None]
        result["avg_save_pctg_weighted"] = sum(saves) / sum(shots) if saves and shots and sum(shots) else None
        result["stat_games_save_pctg"] = min(len(saves), len(shots))
    return result


def _consistency_rows(player_rows: list[dict[str, Any]], identity: dict[str, Any], group: str) -> list[dict[str, Any]]:
    """Return long-form recent-window variability and hit-rate diagnostics."""
    records: list[dict[str, Any]] = []
    for window in WINDOWS:
        selected = player_rows[-window:]
        for stat in _stat_fields(group):
            values = [row["stats"].get(stat) for row in selected if row["stats"].get(stat) is not None]
            count = len(values)
            minimum = MIN_WINDOW_SAMPLES[window]
            threshold = THRESHOLDS.get(stat)
            hit_count = sum(value >= threshold for value in values) if threshold is not None else None
            if count < minimum:
                sample_status = "INSUFFICIENT_SAMPLE"
            elif count < window:
                sample_status = "PARTIAL_WINDOW"
            else:
                sample_status = "FULL_WINDOW"
            mean = sum(values) / count if count else None
            records.append({
                **identity, "window_games_requested": window, "games_in_window": len(selected),
                "stat": stat, "stat_games": count, "minimum_stat_games": minimum,
                "sample_status": sample_status, "avg_value": mean,
                "population_stddev": math.sqrt(sum((value - mean) ** 2 for value in values) / count) if count else None,
                "threshold": threshold, "threshold_hit_count": hit_count,
                "threshold_hit_rate": hit_count / count if count and threshold is not None else None,
                "first_game_date": selected[0]["game_date"], "last_game_date": selected[-1]["game_date"],
            })
    return records


def _identity(rows: list[dict[str, Any]]) -> dict[str, Any]:
    latest = rows[-1]
    return {
        "player_id": latest["player_id"], "player_name": latest["player_name"],
        "position_group": latest["position_group"], "season": latest["season"],
        "game_type": latest["game_type"],
        "team_abbrevs": ";".join(sorted({row["team_abbrev"] for row in rows if row["team_abbrev"]})),
    }


def build_performance_reports(
    input_csv: str | Path, output_dir: str | Path, game_type: int | None = 2
) -> dict[str, Any]:
    """Build descriptive reports for one game type (regular season by default).

    Pass game_type=None to include every game type, or an explicit NHL game type
    integer to create a separate report for that competition.
    """
    rows = _load_games(input_csv, game_type_filter=game_type)
    if not rows:
        raise ValueError("No played player-game rows are available for performance analysis.")
    rows.sort(key=lambda row: (row["game_date"], row["game_id"], row["player_id"]))
    grouped: dict[tuple[int, int, int], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(row["player_id"], row["season"], row["game_type"])].append(row)

    profiles, recent, venues, opponents, consistency = [], [], [], [], []
    for key in sorted(grouped):
        player_rows = grouped[key]
        group = player_rows[0]["position_group"]
        identity = _identity(player_rows)
        profiles.append({
            **identity, "games_played": len(player_rows),
            "first_game_date": player_rows[0]["game_date"],
            "last_game_date": player_rows[-1]["game_date"], **_summary(player_rows, group),
        })
        consistency.extend(_consistency_rows(player_rows, identity, group))
        for window in WINDOWS:
            selected = player_rows[-window:]
            recent.append({
                **identity, "window_games_requested": window, "games_in_window": len(selected),
                "first_game_date": selected[0]["game_date"], "last_game_date": selected[-1]["game_date"],
                **_summary(selected, group),
            })
        for side in ("home", "away"):
            selected = [row for row in player_rows if row["team_side"] == side]
            if selected:
                venues.append({
                    **identity, "venue": side, "games_played": len(selected),
                    "first_game_date": selected[0]["game_date"], "last_game_date": selected[-1]["game_date"],
                    **_summary(selected, group),
                })
        by_opponent: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in player_rows:
            opponent = row.get("opponent_abbrev")
            if opponent:
                by_opponent[opponent].append(row)
        for opponent, selected in sorted(by_opponent.items()):
            opponents.append({
                **identity, "opponent_abbrev": opponent, "games_played": len(selected),
                "minimum_games_for_sample": MIN_OPPONENT_GAMES,
                "sample_status": "ELIGIBLE_FOR_COMPARISON" if len(selected) >= MIN_OPPONENT_GAMES else "INSUFFICIENT_SAMPLE",
                "first_game_date": selected[0]["game_date"], "last_game_date": selected[-1]["game_date"],
                **_summary(selected, group),
            })

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    outputs = {
        "player_profiles.csv": profiles, "recent_form.csv": recent,
        "venue_splits.csv": venues, "opponent_splits.csv": opponents,
        "player_consistency.csv": consistency,
    }
    for filename, records in outputs.items():
        fieldnames = list(dict.fromkeys(field for record in records for field in record)) or ["player_id"]
        with (out / filename).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(records)

    games_with_opponent_mapping = len({
        row["game_id"] for row in rows if row.get("opponent_abbrev")
    })
    games_without_opponent_mapping = len({
        row["game_id"] for row in rows if not row.get("opponent_abbrev")
    })
    metadata = {
        "input_csv": str(input_csv), "game_type_filter": game_type,
        "game_type_label": ({1: "preseason", 2: "regular_season", 3: "playoffs"}.get(game_type, "all_game_types" if game_type is None else "other_competition")),
        "played_player_game_rows": len(rows),
        "unique_player_season_groups": len(grouped), "recent_windows": list(WINDOWS),
        "games_with_opponent_mapping": games_with_opponent_mapping,
        "games_without_opponent_mapping": games_without_opponent_mapping,
        "opponent_split_rows": len(opponents),
        "player_consistency_rows": len(consistency),
        "minimum_window_samples": MIN_WINDOW_SAMPLES,
        "minimum_opponent_games": MIN_OPPONENT_GAMES,
        "consistency_note": "Population standard deviation and observed threshold hit rates are descriptive. Sample-status cutoffs are reporting safeguards, not validated predictive thresholds.",
        "thresholds": THRESHOLDS,
        "threshold_note": "Descriptive checkpoints only; not sportsbook lines or betting recommendations.",
        "limitations": [
            "Outputs summarize observed post-game results; they do not estimate future probabilities.",
            "Historical archive coverage is limited and may not represent a full season.",
            "Missing values remain missing and are excluded from the relevant statistic denominator.",
            "Recent windows count each player's most recent games played, not calendar days or team games missed.",
            "Opponent splits are inferred only when exactly two distinct team abbreviations are present among played-player rows for a game; games without a safe mapping are excluded from opponent splits.",
            "Opponent rows below the minimum of five games are retained but marked INSUFFICIENT_SAMPLE; this is a descriptive screening flag, not proof of reliability.",
            "Player consistency reports use last-5/10/20 played games, exclude missing stat values, and label sample coverage against documented minimum counts.",
            "Population standard deviation describes observed variability; it is not a forecast or probability interval.",
            "Goalie save percentage is weighted as total saves divided by total shots against.",
        ],
        "betting_status": "NO_BET",
    }
    (out / "performance_report.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {
        "played_player_game_rows": len(rows), "unique_player_season_groups": len(grouped),
        "player_profiles": len(profiles), "recent_form_rows": len(recent),
        "venue_split_rows": len(venues), "opponent_split_rows": len(opponents),
        "player_consistency_rows": len(consistency),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build descriptive NHL player performance reports.")
    parser.add_argument("--input", default="data/processed/player_games.csv")
    parser.add_argument("--output-dir", default="data/processed/performance")
    parser.add_argument(
        "--game-type", default="2",
        help="NHL game type to include (default: 2, regular season); use 'all' to include every type.",
    )
    args = parser.parse_args()
    try:
        game_type = None if args.game_type.strip().lower() == "all" else int(args.game_type)
    except ValueError:
        parser.error("--game-type must be an integer or 'all'.")
    result = build_performance_reports(args.input, args.output_dir, game_type=game_type)
    print("Player performance reports complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("These are descriptive summaries, not predictions or betting recommendations.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
