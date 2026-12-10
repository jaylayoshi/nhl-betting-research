"""Descriptive point-streak and recent scoring summaries for NHL skaters.

This module reports completed-game observations only. It does not create forecasts,
model features, betting recommendations, or ticket eligibility signals.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from nhl_research.player_performance import MIN_WINDOW_SAMPLES, _load_games

SCORING_STATS = ("points", "goals", "assists")
WINDOWS = (5, 10)


def _recent_summary(rows: list[dict[str, Any]], window: int) -> dict[str, Any]:
    selected = rows[-window:]
    result: dict[str, Any] = {
        f"games_in_last_{window}": len(selected),
        f"first_game_date_last_{window}": selected[0]["game_date"] if selected else None,
        f"last_game_date_last_{window}": selected[-1]["game_date"] if selected else None,
    }
    for stat in SCORING_STATS:
        values = [row["stats"].get(stat) for row in selected if row["stats"].get(stat) is not None]
        count = len(values)
        minimum = MIN_WINDOW_SAMPLES[window]
        if count < minimum:
            status = "INSUFFICIENT_SAMPLE"
        elif count < window:
            status = "PARTIAL_WINDOW"
        else:
            status = "FULL_WINDOW"
        result[f"{stat}_games_last_{window}"] = count
        result[f"{stat}_total_last_{window}"] = sum(values) if values else None
        result[f"{stat}_avg_last_{window}"] = sum(values) / count if values else None
        result[f"{stat}_sample_status_last_{window}"] = status
    return result


def _current_streak(rows: list[dict[str, Any]]) -> tuple[str, int | None]:
    """Count the latest consecutive point/no-point games; missing data is unknown."""
    if not rows:
        return "NO_GAMES", None
    latest_points = rows[-1]["stats"].get("points")
    if latest_points is None:
        return "DATA_UNAVAILABLE", None
    streak_type = "POINT_STREAK_ACTIVE" if latest_points > 0 else "POINT_DROUGHT_ACTIVE"
    count = 0
    for row in reversed(rows):
        points = row["stats"].get("points")
        if points is None:
            break
        if (points > 0) != (latest_points > 0):
            break
        count += 1
    return streak_type, count


def build_point_streak_report(
    input_csv: str | Path, output_dir: str | Path, game_type: int | None = 2
) -> dict[str, Any]:
    """Build one descriptive point-streak row per skater and season."""
    rows = _load_games(input_csv, game_type_filter=game_type)
    rows = [row for row in rows if row["position_group"] in {"forwards", "defense"}]
    if not rows:
        raise ValueError("No played skater rows are available for point-streak analysis.")
    rows.sort(key=lambda row: (row["game_date"], row["game_id"], row["player_id"]))

    grouped: dict[tuple[int, int, int], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(row["player_id"], row["season"], row["game_type"])].append(row)

    records: list[dict[str, Any]] = []
    for key in sorted(grouped):
        player_rows = grouped[key]
        latest = player_rows[-1]
        valid_points = [row["stats"]["points"] for row in player_rows if row["stats"].get("points") is not None]
        season_avg = sum(valid_points) / len(valid_points) if valid_points else None
        streak_status, streak_games = _current_streak(player_rows)
        identity = {
            "player_id": latest["player_id"],
            "player_name": latest["player_name"],
            "position_group": latest["position_group"],
            "season": latest["season"],
            "game_type": latest["game_type"],
            "team_abbrevs": ";".join(sorted({row["team_abbrev"] for row in player_rows if row["team_abbrev"]})),
            "games_played": len(player_rows),
            "first_game_date": player_rows[0]["game_date"],
            "last_game_date": latest["game_date"],
            "current_point_streak_status": streak_status,
            "current_point_streak_games": streak_games,
            "season_points_games_with_data": len(valid_points),
            "season_points_total": sum(valid_points) if valid_points else None,
            "season_points_avg_per_game": season_avg,
        }
        record = dict(identity)
        for window in WINDOWS:
            record.update(_recent_summary(player_rows, window))
        recent5 = record["points_avg_last_5"]
        if season_avg is None or recent5 is None or record["points_sample_status_last_5"] == "INSUFFICIENT_SAMPLE":
            trend = "INSUFFICIENT_SAMPLE"
        elif recent5 > season_avg:
            trend = "RECENTLY_ABOVE_SEASON_AVERAGE"
        elif recent5 < season_avg:
            trend = "RECENTLY_BELOW_SEASON_AVERAGE"
        else:
            trend = "AT_SEASON_AVERAGE"
        record["last_5_points_vs_season_average"] = trend
        records.append(record)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    output_path = out / "point_streaks.csv"
    fieldnames = list(dict.fromkeys(field for record in records for field in record))
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)

    metadata = {
        "input_csv": str(input_csv),
        "game_type_filter": game_type,
        "player_season_rows": len(records),
        "skater_player_game_rows": len(rows),
        "windows": list(WINDOWS),
        "minimum_window_samples": MIN_WINDOW_SAMPLES,
        "point_streak_definition": "Consecutive completed games played with at least one point, or consecutive completed games played with zero points, ending at the latest game with known points.",
        "limitations": [
            "Only completed games played by the player are counted; missed team games do not extend or break a streak.",
            "A missing points value makes the current streak unavailable when it occurs in the latest game and stops a streak when encountered earlier.",
            "Recent averages exclude missing statistic values and report their observed sample counts.",
            "Season averages use the available completed player-game rows in the selected input dataset and may not represent a full season.",
            "All outputs are descriptive research only and are not forecasts or validated predictive features.",
            "These outputs must not affect model probabilities, candidate eligibility, scores, thresholds, or any ticket category.",
        ],
        "betting_status": "NO_BET",
    }
    (out / "point_streak_report.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {
        "skater_player_game_rows": len(rows),
        "player_season_rows": len(records),
        "output_csv": str(output_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build descriptive NHL player point-streak reports.")
    parser.add_argument("--input", default="data/processed/player_games.csv")
    parser.add_argument("--output-dir", default="data/processed/point_streaks")
    parser.add_argument(
        "--game-type", default="2",
        help="NHL game type to include (default: 2, regular season); use 'all' for every type.",
    )
    args = parser.parse_args()
    try:
        game_type = None if args.game_type.strip().lower() == "all" else int(args.game_type)
    except ValueError:
        parser.error("--game-type must be an integer or 'all'.")
    result = build_point_streak_report(args.input, args.output_dir, game_type=game_type)
    print("Point-streak research report complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Descriptive research only; no predictions or betting recommendations.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
