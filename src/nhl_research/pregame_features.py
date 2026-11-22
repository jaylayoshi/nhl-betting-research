"""Leakage-safe historical pregame features from prior player-game observations.

Each row represents one player-game. Feature columns use only that player's
games with a strictly earlier game_date in the same season and game type.
Current-game statistics are emitted only as target_* labels, never as features.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .player_performance import GOALIE_STATS, SKATER_STATS, THRESHOLDS, WINDOWS, _load_games

CONTEXTS = ("overall", "opponent", "venue")


def _stats_for_group(group: str) -> tuple[str, ...]:
    return GOALIE_STATS if group == "goalies" else SKATER_STATS


def _window_features(history: list[dict[str, Any]], stats: tuple[str, ...], prefix: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for window in WINDOWS:
        selected = history[-window:]
        for stat in stats:
            values = [row["stats"].get(stat) for row in selected if row["stats"].get(stat) is not None]
            count = len(values)
            stem = f"{prefix}_{stat}_last{window}"
            result[f"{stem}_games"] = count
            result[f"{stem}_avg"] = sum(values) / count if count else None
            result[f"{stem}_stddev"] = (
                math.sqrt(sum((value - (sum(values) / count)) ** 2 for value in values) / count)
                if count else None
            )
            threshold = THRESHOLDS.get(stat)
            result[f"{stem}_threshold"] = threshold
            result[f"{stem}_hit_rate"] = (
                sum(value >= threshold for value in values) / count
                if count and threshold is not None else None
            )

        # SOG volume is strongly affected by ice time. Add usage and rate
        # features using only prior games with valid positive TOI. The weighted
        # rate is total prior shots divided by total prior minutes, avoiding
        # equal weighting of short and long appearances.
        if "shots_on_goal" in stats:
            toi_rows = [
                row for row in selected
                if row["stats"].get("toi_seconds") is not None
                and row["stats"]["toi_seconds"] > 0
            ]
            toi_values = [float(row["stats"]["toi_seconds"]) for row in toi_rows]
            result[f"{prefix}_toi_seconds_last{window}_games"] = len(toi_values)
            result[f"{prefix}_toi_seconds_last{window}_avg"] = (
                sum(toi_values) / len(toi_values) if toi_values else None
            )
            result[f"{prefix}_toi_seconds_last{window}_stddev"] = (
                math.sqrt(sum((value - (sum(toi_values) / len(toi_values))) ** 2
                              for value in toi_values) / len(toi_values))
                if toi_values else None
            )
            rate_pairs = [
                (row["stats"].get("shots_on_goal"), row["stats"].get("toi_seconds"))
                for row in selected
                if row["stats"].get("shots_on_goal") is not None
                and row["stats"].get("toi_seconds") is not None
                and row["stats"]["toi_seconds"] > 0
            ]
            rates = [shots * 3600.0 / toi for shots, toi in rate_pairs]
            result[f"{prefix}_shots_per_60_last{window}_games"] = len(rates)
            result[f"{prefix}_shots_per_60_last{window}_avg"] = (
                sum(rates) / len(rates) if rates else None
            )
            result[f"{prefix}_shots_per_60_last{window}_stddev"] = (
                math.sqrt(sum((value - (sum(rates) / len(rates))) ** 2
                              for value in rates) / len(rates))
                if rates else None
            )
            total_toi = sum(toi for _, toi in rate_pairs)
            result[f"{prefix}_shots_per_60_last{window}_weighted_avg"] = (
                sum(shots for shots, _ in rate_pairs) * 3600.0 / total_toi
                if total_toi else None
            )
    return result


def build_pregame_features(
    input_csv: str | Path,
    output_csv: str | Path,
    metadata_path: str | Path | None = None,
    game_type: int | None = 2,
) -> dict[str, Any]:
    """Build one strictly prior-only feature row per played player-game."""
    rows = _load_games(input_csv, game_type_filter=game_type)
    if not rows:
        raise ValueError("No played player-game rows are available for pregame feature engineering.")

    grouped: dict[tuple[int, int, int], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(row["player_id"], row["season"], row["game_type"])].append(row)

    output: list[dict[str, Any]] = []
    for key in sorted(grouped):
        player_rows = sorted(grouped[key], key=lambda row: (row["game_date"], row["game_id"]))
        group = player_rows[0]["position_group"]
        stats = _stats_for_group(group)
        prior: list[dict[str, Any]] = []
        index = 0
        while index < len(player_rows):
            current_date = player_rows[index]["game_date"]
            same_day: list[dict[str, Any]] = []
            while index < len(player_rows) and player_rows[index]["game_date"] == current_date:
                same_day.append(player_rows[index])
                index += 1

            for current in same_day:
                opponent = current.get("opponent_abbrev")
                venue = current["team_side"]
                opponent_history = [
                    item for item in prior
                    if opponent and item.get("opponent_abbrev") == opponent
                ]
                venue_history = [item for item in prior if item["team_side"] == venue]
                identity = {
                    "game_id": current["game_id"],
                    "game_date": current["game_date"],
                    "season": current["season"],
                    "game_type": current["game_type"],
                    "player_id": current["player_id"],
                    "player_name": current["player_name"],
                    "position_group": group,
                    "team_abbrev": current["team_abbrev"],
                    "opponent_abbrev": opponent,
                    "venue": venue,
                    "prior_games_available": len(prior),
                    "opponent_prior_games_available": len(opponent_history),
                    "venue_prior_games_available": len(venue_history),
                    "feature_cutoff_date_exclusive": current_date,
                }
                record = dict(identity)
                record.update(_window_features(prior, stats, "overall"))
                record.update(_window_features(opponent_history, stats, "opponent"))
                record.update(_window_features(venue_history, stats, "venue"))
                for stat in stats:
                    record[f"target_{stat}"] = current["stats"].get(stat)
                if group == "goalies":
                    record["target_save_pctg"] = current["stats"].get("save_pctg")
                output.append(record)

            # Add the entire date batch only after all same-date rows are built.
            prior.extend(same_day)

    output.sort(key=lambda row: (row["game_date"], row["game_id"], row["player_id"]))
    path = Path(output_csv)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(dict.fromkeys(key for record in output for key in record))
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(output)

    metadata = {
        "input_csv": str(input_csv),
        "output_csv": str(output_csv),
        "game_type_filter": game_type,
        "feature_rows": len(output),
        "unique_player_season_groups": len(grouped),
        "windows": list(WINDOWS),
        "contexts": list(CONTEXTS),
        "statistics": {
            "skaters": list(SKATER_STATS),
            "goalies": list(GOALIE_STATS),
        },
        "leakage_controls": [
            "Features use only player games with game_date strictly earlier than the target game date.",
            "All same-date games are excluded from one another's feature history.",
            "History is isolated by player, season, and game type.",
            "Opponent and venue histories use only prior games matching the target opponent or venue.",
            "Current-game outcomes appear only in target_* label columns and are never used as features.",
            "Missing statistics remain missing and are excluded from feature denominators.",
        ],
        "limitations": [
            "This is historical feature construction, not a prediction model or probability estimate.",
            "Historical boxscores are post-game observations; they are used only as lagged observations for later dated games.",
            "No historical pregame lineup, injury, odds, or market snapshots are included.",
            "The feature cutoff is date-based; same-day observations are conservatively excluded.",
        ],
        "betting_status": "NO_BET",
    }
    if metadata_path is not None:
        meta = Path(metadata_path)
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "feature_rows": len(output),
        "unique_player_season_groups": len(grouped),
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build leakage-safe historical NHL pregame features.")
    parser.add_argument("--input", default="data/processed/player_games.csv")
    parser.add_argument("--output", default="data/processed/pregame_features.csv")
    parser.add_argument("--metadata", default="data/processed/pregame_features_report.json")
    parser.add_argument("--game-type", default="2")
    args = parser.parse_args()
    try:
        game_type = None if args.game_type.strip().lower() == "all" else int(args.game_type)
    except ValueError:
        parser.error("--game-type must be an integer or 'all'.")
    result = build_pregame_features(args.input, args.output, args.metadata, game_type)
    print("Leakage-safe pregame feature build complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Features use strictly earlier game dates; current-game outcomes are target labels only.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
