"""Build explicit binary prop-outcome labels from audited pregame feature rows.

This module creates labels only. It does not fit a model, estimate probabilities,
evaluate sportsbook prices, or authorize betting.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

TARGETS = {
    "skaters": {
        "source_field": "target_shots_on_goal",
        "labels": {"sog_2plus": 2, "sog_3plus": 3, "sog_4plus": 4},
    },
    "goalies": {
        "source_field": "target_saves",
        "labels": {"saves_25plus": 25, "saves_28plus": 28, "saves_30plus": 30},
    },
}
IDENTITY_FIELDS = (
    "game_id", "game_date", "season", "game_type", "player_id",
    "player_name", "position_group", "team_abbrev", "opponent_abbrev", "venue",
)


def build_prediction_targets(
    features_csv: str | Path,
    output_csv: str | Path,
    metadata_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create binary threshold labels, retaining missing outcomes as missing."""
    source_path = Path(features_csv)
    if not source_path.is_file():
        raise FileNotFoundError(f"Pregame feature CSV not found: {source_path}")

    records: list[dict[str, Any]] = []
    counters: dict[str, Counter[str]] = {
        label: Counter() for spec in TARGETS.values() for label in spec["labels"]
    }
    seen: set[tuple[str, str]] = set()
    with source_path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        headers = set(reader.fieldnames or [])
        required = set(IDENTITY_FIELDS) | {"target_shots_on_goal", "target_saves"}
        absent = sorted(required - headers)
        if absent:
            raise ValueError("Pregame feature CSV is missing required columns: " + ", ".join(absent))

        for row_number, source in enumerate(reader, start=2):
            group = (source.get("position_group") or "").strip()
            if group not in {"forwards", "defense", "goalies"}:
                raise ValueError(f"Row {row_number}: invalid position_group {group!r}.")
            game_id = (source.get("game_id") or "").strip()
            player_id = (source.get("player_id") or "").strip()
            key = (game_id, player_id)
            if not game_id or not player_id:
                raise ValueError(f"Row {row_number}: game_id and player_id are required.")
            if key in seen:
                raise ValueError(f"Row {row_number}: duplicate player-game key {key}.")
            seen.add(key)

            family = "goalies" if group == "goalies" else "skaters"
            source_field = TARGETS[family]["source_field"]
            raw_value = (source.get(source_field) or "").strip()
            observed: int | None = None
            if raw_value:
                try:
                    number = float(raw_value)
                except ValueError as exc:
                    raise ValueError(f"Row {row_number}: {source_field} must be numeric.") from exc
                if not math.isfinite(number) or number < 0 or not number.is_integer():
                    raise ValueError(f"Row {row_number}: {source_field} must be a finite non-negative integer.")
                observed = int(number)

            record = {field: (source.get(field) or "").strip() for field in IDENTITY_FIELDS}
            record["target_family"] = family
            record["target_observed"] = "" if observed is None else observed
            for label, threshold in TARGETS[family]["labels"].items():
                result = None if observed is None else int(observed >= threshold)
                record[f"label_{label}"] = "" if result is None else result
                counters[label]["observed"] += int(result is not None)
                counters[label]["missing"] += int(result is None)
                counters[label]["positive"] += int(result == 1)
                counters[label]["negative"] += int(result == 0)
            # Explicitly keep the other market family inapplicable, not a zero.
            other_family = "skaters" if family == "goalies" else "goalies"
            for label in TARGETS[other_family]["labels"]:
                record[f"label_{label}"] = ""
            records.append(record)

    output_path = Path(output_csv)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(IDENTITY_FIELDS) + ["target_family", "target_observed"]
    fieldnames += [
        f"label_{label}"
        for family in ("skaters", "goalies")
        for label in TARGETS[family]["labels"]
    ]
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)

    target_report: dict[str, Any] = {}
    for family, spec in TARGETS.items():
        for label, threshold in spec["labels"].items():
            counts = counters[label]
            observed = counts["observed"]
            target_report[label] = {
                "family": family,
                "source_field": spec["source_field"],
                "threshold_inclusive": threshold,
                "observed": observed,
                "positive": counts["positive"],
                "negative": counts["negative"],
                "missing": counts["missing"],
                "positive_rate": counts["positive"] / observed if observed else None,
            }

    metadata = {
        "input_csv": str(features_csv),
        "output_csv": str(output_csv),
        "rows": len(records),
        "unique_player_game_keys": len(seen),
        "targets": target_report,
        "label_policy": [
            "Labels are binary outcomes from the current game's target_* boxscore fields.",
            "A positive label means the observed statistic is greater than or equal to the named threshold.",
            "Missing target statistics remain blank and are excluded from observed denominators.",
            "Labels for the other position family are blank because that market is not applicable.",
            "These are outcome labels, not model predictions or probability estimates.",
        ],
        "limitations": [
            "Historical boxscore labels do not establish that historical pregame lineup, injury, odds, or market data was available.",
            "No sportsbook odds, implied probabilities, closing-line value, or expected value are evaluated.",
            "Class prevalence is descriptive and is not a future probability.",
            "Chronological out-of-sample model validation and calibration are still required.",
        ],
        "betting_status": "NO_BET",
    }
    if metadata_path is not None:
        path = Path(metadata_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return {
        "rows": len(records),
        "unique_player_game_keys": len(seen),
        "target_count": len(target_report),
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build binary NHL player-prop outcome labels.")
    parser.add_argument("--input", default="data/processed/pregame_features.csv")
    parser.add_argument("--output", default="data/processed/prediction_targets.csv")
    parser.add_argument("--metadata", default="data/processed/prediction_targets_report.json")
    args = parser.parse_args()
    result = build_prediction_targets(args.input, args.output, args.metadata)
    print("Prediction target label build complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Labels are outcomes only; no predictions or betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
