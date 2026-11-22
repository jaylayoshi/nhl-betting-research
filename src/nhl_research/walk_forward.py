"""Repeated expanding-window walk-forward validation for NHL prop baselines.

Each fold trains only on earlier game dates and evaluates on the next
chronological block. All games on a date stay together. Results are compared
with a fold-specific constant training-prevalence benchmark.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .baseline_models import (
    IDENTITY_OUTPUT_FIELDS,
    MIN_CLASS_ROWS,
    MIN_TEST_ROWS,
    MIN_TRAIN_ROWS,
    _feature_columns,
    _matrix,
    _metrics,
    _read_csv,
)
from .prediction_targets import TARGETS


def build_walk_forward_validation(
    features_csv: str | Path,
    targets_csv: str | Path,
    predictions_csv: str | Path,
    report_json: str | Path,
    initial_train_fraction: float = 0.50,
    folds: int = 5,
    include_usage_features: bool = True,
    usage_feature_mode: str | None = None,
) -> dict[str, Any]:
    """Run expanding-window validation over consecutive future date blocks."""
    if not 0.30 <= initial_train_fraction < 0.80:
        raise ValueError("initial_train_fraction must be between 0.30 and 0.80.")
    if folds < 2 or folds > 10:
        raise ValueError("folds must be between 2 and 10.")

    feature_headers, feature_rows = _read_csv(features_csv)
    target_headers, target_rows = _read_csv(targets_csv)
    feature_by_key: dict[tuple[str, str], dict[str, str]] = {}
    for row_number, row in enumerate(feature_rows, start=2):
        key = ((row.get("game_id") or "").strip(), (row.get("player_id") or "").strip())
        if not all(key) or key in feature_by_key:
            raise ValueError(f"Feature CSV has a missing or duplicate player-game key at row {row_number}.")
        feature_by_key[key] = row

    target_by_key: dict[tuple[str, str], dict[str, str]] = {}
    for row_number, row in enumerate(target_rows, start=2):
        key = ((row.get("game_id") or "").strip(), (row.get("player_id") or "").strip())
        if not all(key) or key in target_by_key:
            raise ValueError(f"Target CSV has a missing or duplicate player-game key at row {row_number}.")
        target_by_key[key] = row
    if set(feature_by_key) != set(target_by_key):
        raise ValueError("Feature and target CSV player-game keys do not match exactly.")

    required_labels = {f"label_{label}" for spec in TARGETS.values() for label in spec["labels"]}
    missing = sorted(required_labels - set(target_headers))
    if missing:
        raise ValueError("Target CSV is missing label columns: " + ", ".join(missing))

    dates = sorted({row.get("game_date", "") for row in feature_rows if row.get("game_date")})
    for value in dates:
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Invalid game_date in feature CSV: {value!r}") from exc
    initial_count = int(len(dates) * initial_train_fraction)
    if initial_count < 1 or len(dates) - initial_count < folds:
        raise ValueError("Not enough unique dates for the requested initial training window and folds.")

    future_blocks = [list(block) for block in np.array_split(np.asarray(dates[initial_count:], dtype=object), folds)]
    if any(not block for block in future_blocks):
        raise ValueError("At least one walk-forward test fold would be empty.")

    feature_columns = _feature_columns(feature_headers)
    mode = usage_feature_mode or ("all" if include_usage_features else "none")
    if mode not in {"all", "none", "toi_only", "shots_per_60_only"}:
        raise ValueError("usage_feature_mode must be all, none, toi_only, or shots_per_60_only.")
    if mode == "none":
        feature_columns = [name for name in feature_columns if "_toi_seconds_" not in name and "_shots_per_60_" not in name]
    elif mode == "toi_only":
        feature_columns = [name for name in feature_columns if "_shots_per_60_" not in name]
    elif mode == "shots_per_60_only":
        feature_columns = [name for name in feature_columns if "_toi_seconds_" not in name]
    if not feature_columns:
        raise ValueError("No eligible features remain for the selected usage feature mode.")
    if any(name.startswith(("target_", "label_")) for name in feature_columns):
        raise ValueError("A target/outcome column was incorrectly selected as a model feature.")

    report_targets: dict[str, Any] = {}
    all_predictions: list[dict[str, Any]] = []
    for family, spec in TARGETS.items():
        family_groups = {"goalies"} if family == "goalies" else {"forwards", "defense"}
        for label in spec["labels"]:
            label_column = f"label_{label}"
            fold_reports: list[dict[str, Any]] = []
            target_predictions: list[dict[str, Any]] = []
            for fold_index, block in enumerate(future_blocks, start=1):
                test_start, test_end = str(block[0]), str(block[-1])
                training_cutoff = test_start
                train = [
                    row for row in feature_rows
                    if row["game_date"] < training_cutoff
                    and row.get("position_group") in family_groups
                    and (target_by_key[(row["game_id"], row["player_id"])].get(label_column) or "").strip() in {"0", "1"}
                ]
                test = [
                    row for row in feature_rows
                    if test_start <= row["game_date"] <= test_end
                    and row.get("position_group") in family_groups
                    and (target_by_key[(row["game_id"], row["player_id"])].get(label_column) or "").strip() in {"0", "1"}
                ]
                actual_train = np.asarray(
                    [int(target_by_key[(row["game_id"], row["player_id"])][label_column]) for row in train],
                    dtype=int,
                )
                actual_test = np.asarray(
                    [int(target_by_key[(row["game_id"], row["player_id"])][label_column]) for row in test],
                    dtype=int,
                )
                positives_train = int(actual_train.sum())
                negatives_train = int(len(actual_train) - positives_train)
                positives_test = int(actual_test.sum())
                negatives_test = int(len(actual_test) - positives_test)
                fold_entry: dict[str, Any] = {
                    "fold": fold_index,
                    "training_last_date": dates[dates.index(test_start) - 1],
                    "test_first_date": test_start,
                    "test_last_date": test_end,
                    "train_rows": len(train),
                    "test_rows": len(test),
                    "train_positive": positives_train,
                    "train_negative": negatives_train,
                    "test_positive": positives_test,
                    "test_negative": negatives_test,
                    "status": "SKIPPED",
                    "reason": None,
                    "prevalence_baseline": None,
                    "model": None,
                }
                if len(train) < MIN_TRAIN_ROWS or len(test) < MIN_TEST_ROWS:
                    fold_entry["reason"] = "Insufficient train or test rows for configured minimum."
                elif min(positives_train, negatives_train, positives_test, negatives_test) < MIN_CLASS_ROWS:
                    fold_entry["reason"] = "At least one train or test class has too few examples."
                else:
                    prevalence = float(actual_train.mean())
                    baseline_probabilities = np.full(len(actual_test), prevalence, dtype=float)
                    model = Pipeline([
                        ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
                        ("scaler", StandardScaler()),
                        ("classifier", LogisticRegression(C=1.0, max_iter=1000, solver="lbfgs", random_state=17)),
                    ])
                    model.fit(_matrix(train, feature_columns), actual_train)
                    model_probabilities = model.predict_proba(_matrix(test, feature_columns))[:, 1]
                    fold_entry["status"] = "EVALUATED"
                    fold_entry["prevalence_baseline"] = {
                        "training_prevalence": prevalence,
                        **_metrics(actual_test, baseline_probabilities),
                    }
                    fold_entry["model"] = _metrics(actual_test, model_probabilities)
                    fold_entry["brier_improvement_vs_baseline"] = (
                        fold_entry["prevalence_baseline"]["brier_score"] - fold_entry["model"]["brier_score"]
                    )
                    fold_entry["log_loss_improvement_vs_baseline"] = (
                        fold_entry["prevalence_baseline"]["log_loss"] - fold_entry["model"]["log_loss"]
                    )
                    for row, actual, probability, baseline_probability in zip(
                        test, actual_test, model_probabilities, baseline_probabilities
                    ):
                        record = {field: row.get(field, "") for field in IDENTITY_OUTPUT_FIELDS}
                        record.update({
                            "target_label": label,
                            "fold": fold_index,
                            "actual": int(actual),
                            "model_probability": float(probability),
                            "training_prevalence_probability": float(baseline_probability),
                            "training_cutoff_exclusive": training_cutoff,
                        })
                        target_predictions.append(record)
                fold_reports.append(fold_entry)

            evaluated_folds = [item for item in fold_reports if item["status"] == "EVALUATED"]
            if target_predictions:
                actual_all = np.asarray([item["actual"] for item in target_predictions], dtype=int)
                probability_all = np.asarray([item["model_probability"] for item in target_predictions], dtype=float)
                baseline_all = np.asarray(
                    [item["training_prevalence_probability"] for item in target_predictions], dtype=float
                )
                aggregate = {
                    "rows": len(target_predictions),
                    "model": _metrics(actual_all, probability_all),
                    "prevalence_baseline": _metrics(actual_all, baseline_all),
                    "brier_improvement_vs_baseline": float(
                        _metrics(actual_all, baseline_all)["brier_score"] - _metrics(actual_all, probability_all)["brier_score"]
                    ),
                    "log_loss_improvement_vs_baseline": float(
                        _metrics(actual_all, baseline_all)["log_loss"] - _metrics(actual_all, probability_all)["log_loss"]
                    ),
                }
            else:
                aggregate = None
            report_targets[label] = {
                "family": family,
                "threshold": spec["labels"][label],
                "status": "EVALUATED" if evaluated_folds else "SKIPPED",
                "evaluated_fold_count": len(evaluated_folds),
                "requested_fold_count": folds,
                "folds": fold_reports,
                "aggregate_out_of_fold": aggregate,
                "folds_beating_benchmark": {
                    "brier": sum(item["brier_improvement_vs_baseline"] > 0 for item in evaluated_folds),
                    "log_loss": sum(item["log_loss_improvement_vs_baseline"] > 0 for item in evaluated_folds),
                },
            }
            all_predictions.extend(target_predictions)

    predictions_path = Path(predictions_csv)
    predictions_path.parent.mkdir(parents=True, exist_ok=True)
    output_fields = list(IDENTITY_OUTPUT_FIELDS) + [
        "target_label", "fold", "actual", "model_probability",
        "training_prevalence_probability", "training_cutoff_exclusive",
    ]
    with predictions_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=output_fields)
        writer.writeheader()
        writer.writerows(all_predictions)

    evaluated_targets = sum(item["evaluated_fold_count"] > 0 for item in report_targets.values())
    report = {
        "validation_method": "expanding-window walk-forward by unique game_date",
        "initial_train_fraction": initial_train_fraction,
        "requested_folds": folds,
        "unique_game_dates": len(dates),
        "initial_training_last_date": dates[initial_count - 1],
        "fold_date_ranges": [
            {"fold": index, "first_date": str(block[0]), "last_date": str(block[-1])}
            for index, block in enumerate(future_blocks, start=1)
        ],
        "same_date_games_stay_in_same_partition": True,
        "feature_columns": feature_columns,
        "usage_features_included": mode != "none",
        "usage_feature_mode": mode,
        "excluded_usage_feature_patterns": {
            "all": [], "none": ["_toi_seconds_", "_shots_per_60_"],
            "toi_only": ["_shots_per_60_"], "shots_per_60_only": ["_toi_seconds_"],
        }[mode],
        "model": "median imputation + standardization + L2-regularized logistic regression, refit each fold",
        "benchmark": "fold-specific constant prevalence from that fold's training data",
        "minimums": {
            "train_rows": MIN_TRAIN_ROWS,
            "test_rows": MIN_TEST_ROWS,
            "examples_per_class_in_each_partition": MIN_CLASS_ROWS,
        },
        "targets": report_targets,
        "evaluated_target_count": evaluated_targets,
        "prediction_rows": len(all_predictions),
        "limitations": [
            "Expanding-window validation is stronger than one holdout but remains historical retrospective evaluation.",
            "Each fold trains only on dates strictly before its test block; all same-date games remain together.",
            "Aggregate metrics pool out-of-fold predictions; fold-specific metrics are also reported to expose temporal instability.",
            "Historical boxscore features do not establish actual pregame availability of lineup, injury, odds, or market information.",
            "Calibration, sportsbook odds, closing-line value, expected value, and parlay dependence are not evaluated.",
            "No universal performance pass threshold is asserted; results must be reviewed across folds and against the fold-specific prevalence benchmark.",
        ],
        "betting_status": "NO_BET",
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "initial_training_last_date": dates[initial_count - 1],
        "first_test_date": str(future_blocks[0][0]),
        "last_test_date": str(future_blocks[-1][-1]),
        "requested_folds": folds,
        "evaluated_target_count": evaluated_targets,
        "prediction_rows": len(all_predictions),
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run expanding-window NHL prop walk-forward validation.")
    parser.add_argument("--features", default="data/processed/pregame_features.csv")
    parser.add_argument("--targets", default="data/processed/prediction_targets.csv")
    parser.add_argument("--predictions", default="data/processed/walk_forward_predictions.csv")
    parser.add_argument("--report", default="data/processed/walk_forward_report.json")
    parser.add_argument("--initial-train-fraction", type=float, default=0.50)
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--exclude-usage-features", action="store_true", help="Exclude lagged TOI and shots-per-60 features for controlled ablation.")
    parser.add_argument("--usage-feature-mode", choices=["all", "none", "toi_only", "shots_per_60_only"], default=None)
    args = parser.parse_args()
    result = build_walk_forward_validation(
        args.features, args.targets, args.predictions, args.report,
        args.initial_train_fraction, args.folds, not args.exclude_usage_features,
        args.usage_feature_mode,
    )
    print("Walk-forward validation complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Walk-forward probabilities are experimental research estimates, not betting recommendations.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
