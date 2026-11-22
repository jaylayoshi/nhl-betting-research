"""Four-way paired ablation of lagged TOI and shots-per-60 feature groups."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from .walk_forward import build_walk_forward_validation


MODES = ("none", "toi_only", "shots_per_60_only", "all")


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


def build_feature_group_ablation(
    features_csv: str | Path,
    targets_csv: str | Path,
    output_dir: str | Path,
    report_json: str | Path,
    initial_train_fraction: float = 0.50,
    folds: int = 5,
) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    reports: dict[str, dict[str, Any]] = {}
    predictions: dict[str, dict[tuple[str, str, str], dict[str, str]]] = {}

    for mode in MODES:
        prediction_path = output / f"walk_forward_{mode}.csv"
        report_path = output / f"walk_forward_{mode}_report.json"
        build_walk_forward_validation(
            features_csv, targets_csv, prediction_path, report_path,
            initial_train_fraction, folds, usage_feature_mode=mode,
        )
        reports[mode] = _read_json(report_path)
        predictions[mode] = _read_predictions(prediction_path)

    reference = reports["none"]
    reference_keys = set(predictions["none"])
    for mode in MODES[1:]:
        if reports[mode]["fold_date_ranges"] != reference["fold_date_ranges"]:
            raise ValueError(f"{mode} variant does not use identical chronological folds.")
        if set(predictions[mode]) != reference_keys:
            raise ValueError(f"{mode} variant does not produce identical out-of-fold prediction keys.")
        for key in reference_keys:
            base, candidate = predictions["none"][key], predictions[mode][key]
            for field in ("actual", "fold", "game_date", "training_cutoff_exclusive"):
                if base[field] != candidate[field]:
                    raise ValueError(f"Prediction alignment mismatch for {mode}, {key}, field {field}.")

    comparisons: dict[str, Any] = {}
    labels = reports["none"]["targets"]
    for label in labels:
        target_variants: dict[str, Any] = {}
        for mode in MODES:
            target = reports[mode]["targets"][label]
            aggregate = target["aggregate_out_of_fold"]
            target_variants[mode] = {
                "status": target["status"],
                "rows": aggregate["rows"] if aggregate else 0,
                "model": aggregate["model"] if aggregate else None,
                "folds_beating_prevalence": target["folds_beating_benchmark"],
                "fold_metrics": [
                    {
                        "fold": item["fold"],
                        "status": item["status"],
                        "brier_score": item["model"]["brier_score"] if item["model"] else None,
                        "log_loss": item["model"]["log_loss"] if item["model"] else None,
                    }
                    for item in target["folds"]
                ],
            }
        base_model = target_variants["none"]["model"]
        for mode in ("toi_only", "shots_per_60_only", "all"):
            model = target_variants[mode]["model"]
            target_variants[mode]["improvement_vs_none"] = (
                {
                    "brier": base_model["brier_score"] - model["brier_score"],
                    "log_loss": base_model["log_loss"] - model["log_loss"],
                }
                if base_model and model else None
            )
        comparisons[label] = target_variants

    report = {
        "experiment": "four-way paired expanding-window feature-group ablation",
        "variants": {
            "none": "Neither lagged TOI nor shots-per-60 features",
            "toi_only": "Lagged TOI features only",
            "shots_per_60_only": "Lagged shots-per-60 features only",
            "all": "Both lagged TOI and shots-per-60 features",
        },
        "same_fold_dates": True,
        "same_out_of_fold_prediction_keys": True,
        "same_actuals_and_cutoffs": True,
        "out_of_fold_prediction_rows_per_variant": len(reference_keys),
        "fold_date_ranges": reference["fold_date_ranges"],
        "feature_counts": {mode: len(reports[mode]["feature_columns"]) for mode in MODES},
        "targets": comparisons,
        "interpretation": (
            "Positive improvement_vs_none values mean lower prediction error than the "
            "variant without either usage feature group. Compare aggregate and fold metrics; "
            "this experiment does not establish market edge, closing-line value, or profitability."
        ),
        "betting_status": "NO_BET",
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "variants": len(MODES),
        "targets_compared": len(comparisons),
        "oof_rows_per_variant": len(reference_keys),
        "report": str(report_path),
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run paired TOI and shots-per-60 feature-group ablations.")
    parser.add_argument("--features", default="data/processed/pregame_features.csv")
    parser.add_argument("--targets", default="data/processed/prediction_targets.csv")
    parser.add_argument("--output-dir", default="data/processed/feature_group_ablation")
    parser.add_argument("--report", default="data/processed/feature_group_ablation_report.json")
    parser.add_argument("--initial-train-fraction", type=float, default=0.50)
    parser.add_argument("--folds", type=int, default=5)
    args = parser.parse_args()
    result = build_feature_group_ablation(
        args.features, args.targets, args.output_dir, args.report,
        args.initial_train_fraction, args.folds,
    )
    print("Four-way feature-group ablation complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("This is a predictive experiment, not evidence of betting profitability.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
