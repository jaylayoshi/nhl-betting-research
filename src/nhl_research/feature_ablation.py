"""Paired walk-forward ablation for lagged TOI and shots-per-60 features.

Both variants use identical player-game rows, targets, date folds, model settings,
and prevalence benchmarks. Only the selected feature columns differ.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from .walk_forward import build_walk_forward_validation


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_predictions(path: Path) -> dict[tuple[str, str, str], dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    result: dict[tuple[str, str, str], dict[str, str]] = {}
    for row in rows:
        key = (row["target_label"], row["game_id"], row["player_id"])
        if key in result:
            raise ValueError(f"Duplicate out-of-fold prediction key: {key}")
        result[key] = row
    return result


def build_feature_ablation(
    features_csv: str | Path,
    targets_csv: str | Path,
    output_dir: str | Path,
    report_json: str | Path,
    initial_train_fraction: float = 0.50,
    folds: int = 5,
) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    with_predictions = output / "walk_forward_with_usage_features.csv"
    with_report = output / "walk_forward_with_usage_features_report.json"
    without_predictions = output / "walk_forward_without_usage_features.csv"
    without_report = output / "walk_forward_without_usage_features_report.json"

    build_walk_forward_validation(
        features_csv, targets_csv, with_predictions, with_report,
        initial_train_fraction, folds, True,
    )
    build_walk_forward_validation(
        features_csv, targets_csv, without_predictions, without_report,
        initial_train_fraction, folds, False,
    )
    with_data = _read_json(with_report)
    without_data = _read_json(without_report)
    with_oof = _read_predictions(with_predictions)
    without_oof = _read_predictions(without_predictions)

    if with_data["fold_date_ranges"] != without_data["fold_date_ranges"]:
        raise ValueError("Ablation variants do not use identical chronological fold date ranges.")
    if set(with_oof) != set(without_oof):
        raise ValueError("Ablation variants do not produce identical out-of-fold prediction keys.")
    for key in with_oof:
        left, right = with_oof[key], without_oof[key]
        for field in ("actual", "fold", "game_date", "training_cutoff_exclusive"):
            if left[field] != right[field]:
                raise ValueError(f"Ablation prediction alignment mismatch for {key} field {field}.")

    comparisons: dict[str, Any] = {}
    for label, full_target in with_data["targets"].items():
        reduced_target = without_data["targets"][label]
        full_aggregate = full_target["aggregate_out_of_fold"]
        reduced_aggregate = reduced_target["aggregate_out_of_fold"]
        if full_aggregate is None or reduced_aggregate is None:
            comparisons[label] = {"status": "INSUFFICIENT_DATA"}
            continue
        comparisons[label] = {
            "status": "COMPARED",
            "rows": full_aggregate["rows"],
            "with_usage_features": full_aggregate["model"],
            "without_usage_features": reduced_aggregate["model"],
            "brier_improvement_from_usage_features": (
                reduced_aggregate["model"]["brier_score"] - full_aggregate["model"]["brier_score"]
            ),
            "log_loss_improvement_from_usage_features": (
                reduced_aggregate["model"]["log_loss"] - full_aggregate["model"]["log_loss"]
            ),
            "folds": [
                {
                    "fold": full_fold["fold"],
                    "with_usage_brier": full_fold["model"]["brier_score"] if full_fold["model"] else None,
                    "without_usage_brier": reduced_fold["model"]["brier_score"] if reduced_fold["model"] else None,
                    "brier_improvement_from_usage_features": (
                        reduced_fold["model"]["brier_score"] - full_fold["model"]["brier_score"]
                        if full_fold["model"] and reduced_fold["model"] else None
                    ),
                    "with_usage_log_loss": full_fold["model"]["log_loss"] if full_fold["model"] else None,
                    "without_usage_log_loss": reduced_fold["model"]["log_loss"] if reduced_fold["model"] else None,
                    "log_loss_improvement_from_usage_features": (
                        reduced_fold["model"]["log_loss"] - full_fold["model"]["log_loss"]
                        if full_fold["model"] and reduced_fold["model"] else None
                    ),
                }
                for full_fold, reduced_fold in zip(full_target["folds"], reduced_target["folds"])
            ],
        }

    report = {
        "experiment": "paired expanding-window feature ablation",
        "feature_group": ["lagged TOI seconds", "lagged shots per 60 minutes"],
        "with_usage_feature_count": len(with_data["feature_columns"]),
        "without_usage_feature_count": len(without_data["feature_columns"]),
        "excluded_feature_patterns": ["_toi_seconds_", "_shots_per_60_"],
        "same_fold_dates": True,
        "same_out_of_fold_prediction_keys": True,
        "same_actuals_and_cutoffs": True,
        "out_of_fold_prediction_rows_per_variant": len(with_oof),
        "fold_date_ranges": with_data["fold_date_ranges"],
        "targets": comparisons,
        "interpretation": (
            "Positive improvement values mean the model with TOI/shots-per-60 features "
            "had lower error. Review aggregate and fold-level results; this experiment "
            "does not establish market edge or profitability."
        ),
        "betting_status": "NO_BET",
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "targets_compared": sum(item["status"] == "COMPARED" for item in comparisons.values()),
        "oof_rows_per_variant": len(with_oof),
        "report": str(report_path),
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare walk-forward models with and without TOI/rate features.")
    parser.add_argument("--features", default="data/processed/pregame_features.csv")
    parser.add_argument("--targets", default="data/processed/prediction_targets.csv")
    parser.add_argument("--output-dir", default="data/processed/feature_ablation")
    parser.add_argument("--report", default="data/processed/feature_ablation_report.json")
    parser.add_argument("--initial-train-fraction", type=float, default=0.50)
    parser.add_argument("--folds", type=int, default=5)
    args = parser.parse_args()
    result = build_feature_ablation(
        args.features, args.targets, args.output_dir, args.report,
        args.initial_train_fraction, args.folds,
    )
    print("Paired feature-ablation experiment complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("This is a predictive feature experiment, not evidence of betting profitability.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
