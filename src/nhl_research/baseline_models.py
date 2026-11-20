"""Chronological baseline models for NHL player-prop outcomes.

Fits separate regularized logistic-regression models for each binary target,
using only lagged pregame feature columns. A final chronological date block is
held out and compared with a constant training-prevalence baseline.

This is an initial research benchmark, not a validated betting model.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .prediction_targets import TARGETS, IDENTITY_FIELDS

IDENTITY_OUTPUT_FIELDS = (
    "game_id", "game_date", "season", "game_type", "player_id", "player_name",
    "position_group", "team_abbrev", "opponent_abbrev", "venue",
)
MIN_TRAIN_ROWS = 100
MIN_TEST_ROWS = 30
MIN_CLASS_ROWS = 2


def _read_csv(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Required CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _feature_columns(headers: list[str]) -> list[str]:
    suffixes = ("_games", "_avg", "_stddev", "_hit_rate")
    columns = [
        name for name in headers
        if name in {"prior_games_available", "opponent_prior_games_available", "venue_prior_games_available"}
        or name.endswith(suffixes)
    ]
    if not columns:
        raise ValueError("No eligible lagged numeric feature columns were found.")
    return columns


def _matrix(rows: list[dict[str, str]], columns: list[str]) -> np.ndarray:
    matrix = np.full((len(rows), len(columns)), np.nan, dtype=float)
    for row_index, row in enumerate(rows):
        for column_index, name in enumerate(columns):
            raw = (row.get(name) or "").strip()
            if not raw:
                continue
            try:
                value = float(raw)
            except ValueError:
                continue
            if math.isfinite(value):
                matrix[row_index, column_index] = value
    return matrix


def _metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float | None]:
    result: dict[str, float | None] = {
        "brier_score": float(brier_score_loss(actual, predicted)),
        "log_loss": float(log_loss(actual, predicted, labels=[0, 1])),
        "roc_auc": None,
        "average_precision": None,
    }
    if len(np.unique(actual)) == 2:
        result["roc_auc"] = float(roc_auc_score(actual, predicted))
        result["average_precision"] = float(average_precision_score(actual, predicted))
    return result


def build_baseline_models(
    features_csv: str | Path,
    targets_csv: str | Path,
    predictions_csv: str | Path,
    report_json: str | Path,
    train_fraction: float = 0.80,
) -> dict[str, Any]:
    """Fit six baseline models with a date-ordered holdout and prevalence benchmark."""
    if not 0.5 <= train_fraction < 1.0:
        raise ValueError("train_fraction must be at least 0.5 and less than 1.0.")

    feature_headers, feature_rows = _read_csv(features_csv)
    target_headers, target_rows = _read_csv(targets_csv)
    feature_keys: dict[tuple[str, str], dict[str, str]] = {}
    for row_number, row in enumerate(feature_rows, start=2):
        key = ((row.get("game_id") or "").strip(), (row.get("player_id") or "").strip())
        if not all(key) or key in feature_keys:
            raise ValueError(f"Feature CSV has a missing or duplicate player-game key at row {row_number}.")
        feature_keys[key] = row

    target_keys: set[tuple[str, str]] = set()
    for row_number, row in enumerate(target_rows, start=2):
        key = ((row.get("game_id") or "").strip(), (row.get("player_id") or "").strip())
        if not all(key) or key in target_keys:
            raise ValueError(f"Target CSV has a missing or duplicate player-game key at row {row_number}.")
        target_keys.add(key)
    if target_keys != set(feature_keys):
        raise ValueError("Feature and target CSV player-game keys do not match exactly.")

    required_target_columns = {
        f"label_{label}" for spec in TARGETS.values() for label in spec["labels"]
    }
    missing_columns = sorted(required_target_columns - set(target_headers))
    if missing_columns:
        raise ValueError("Target CSV is missing label columns: " + ", ".join(missing_columns))

    dates = sorted({row.get("game_date", "") for row in feature_rows if row.get("game_date")})
    for value in dates:
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Invalid game_date in feature CSV: {value!r}") from exc
    if len(dates) < 2:
        raise ValueError("At least two distinct game dates are required for chronological validation.")
    split_index = max(1, min(len(dates) - 1, int(len(dates) * train_fraction)))
    cutoff_date = dates[split_index]

    target_by_key = {
        ((row.get("game_id") or "").strip(), (row.get("player_id") or "").strip()): row
        for row in target_rows
    }
    columns = _feature_columns(feature_headers)
    # Explicitly exclude identifiers, target labels, and all current-game outcomes.
    if any(name.startswith(("target_", "label_")) for name in columns):
        raise ValueError("A target/outcome column was incorrectly selected as a model feature.")

    train_rows = [row for row in feature_rows if row["game_date"] < cutoff_date]
    test_rows = [row for row in feature_rows if row["game_date"] >= cutoff_date]
    report_targets: dict[str, Any] = {}
    prediction_records: list[dict[str, Any]] = []

    for family, spec in TARGETS.items():
        family_groups = {"goalies"} if family == "goalies" else {"forwards", "defense"}
        family_train = [
            row for row in train_rows
            if row.get("position_group") in family_groups
            and (target_by_key[(row["game_id"], row["player_id"])].get("label_" + next(iter(spec["labels"]))) is not None)
        ]
        # Each label has its own missingness filter; do not assume target completeness.
        for label in spec["labels"]:
            label_column = f"label_{label}"
            train = [
                row for row in train_rows
                if row.get("position_group") in family_groups
                and (target_by_key[(row["game_id"], row["player_id"])].get(label_column) or "").strip() in {"0", "1"}
            ]
            test = [
                row for row in test_rows
                if row.get("position_group") in family_groups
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
            entry: dict[str, Any] = {
                "family": family,
                "threshold": spec["labels"][label],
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
                entry["reason"] = "Insufficient train or holdout rows for the configured minimum."
            elif min(positives_train, negatives_train, positives_test, negatives_test) < MIN_CLASS_ROWS:
                entry["reason"] = "At least one train or holdout class has too few examples."
            else:
                prevalence = float(actual_train.mean())
                baseline_probs = np.full(len(actual_test), prevalence, dtype=float)
                model = Pipeline([
                    ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
                    ("scaler", StandardScaler()),
                    ("classifier", LogisticRegression(C=1.0, max_iter=1000, solver="lbfgs", random_state=17)),
                ])
                model.fit(_matrix(train, columns), actual_train)
                model_probs = model.predict_proba(_matrix(test, columns))[:, 1]
                entry["status"] = "EVALUATED"
                entry["prevalence_baseline"] = {
                    "training_prevalence": prevalence,
                    **_metrics(actual_test, baseline_probs),
                }
                entry["model"] = _metrics(actual_test, model_probs)
                entry["brier_improvement_vs_baseline"] = (
                    entry["prevalence_baseline"]["brier_score"] - entry["model"]["brier_score"]
                )
                entry["log_loss_improvement_vs_baseline"] = (
                    entry["prevalence_baseline"]["log_loss"] - entry["model"]["log_loss"]
                )
                for row, actual, probability, baseline_probability in zip(
                    test, actual_test, model_probs, baseline_probs
                ):
                    output = {field: row.get(field, "") for field in IDENTITY_OUTPUT_FIELDS}
                    output.update({
                        "target_label": label,
                        "actual": int(actual),
                        "model_probability": float(probability),
                        "training_prevalence_probability": float(baseline_probability),
                        "training_cutoff_exclusive": cutoff_date,
                    })
                    prediction_records.append(output)
            report_targets[label] = entry

    output_path = Path(predictions_csv)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_fields = list(IDENTITY_OUTPUT_FIELDS) + [
        "target_label", "actual", "model_probability",
        "training_prevalence_probability", "training_cutoff_exclusive",
    ]
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=output_fields)
        writer.writeheader()
        writer.writerows(prediction_records)

    evaluated = sum(item["status"] == "EVALUATED" for item in report_targets.values())
    report = {
        "features_csv": str(features_csv),
        "targets_csv": str(targets_csv),
        "predictions_csv": str(predictions_csv),
        "date_split": {
            "method": "global chronological split by unique game_date",
            "train_fraction_requested": train_fraction,
            "unique_game_dates": len(dates),
            "training_last_date": dates[split_index - 1],
            "holdout_first_date": cutoff_date,
            "holdout_last_date": dates[-1],
            "same_date_games_stay_in_same_partition": True,
        },
        "feature_columns": columns,
        "model": "median imputation + standardization + L2-regularized logistic regression",
        "benchmark": "constant training-set positive prevalence",
        "minimums": {
            "train_rows": MIN_TRAIN_ROWS,
            "holdout_rows": MIN_TEST_ROWS,
            "examples_per_class_in_each_partition": MIN_CLASS_ROWS,
        },
        "targets": report_targets,
        "evaluated_target_count": evaluated,
        "prediction_rows": len(prediction_records),
        "limitations": [
            "This is a first baseline benchmark, not a selected or validated betting model.",
            "All features are lagged boxscore summaries; historical pregame lineup, injury, odds, and market snapshots are unavailable.",
            "Date-based features conservatively exclude same-date games, but do not establish actual pregame information availability.",
            "One chronological holdout is not a substitute for repeated walk-forward validation.",
            "Calibration, market comparison, closing-line value, expected value, and parlay dependence are not evaluated.",
            "Metrics must be interpreted against the training-prevalence benchmark; no universal pass threshold is asserted.",
        ],
        "betting_status": "NO_BET",
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "training_last_date": dates[split_index - 1],
        "holdout_first_date": cutoff_date,
        "evaluated_target_count": evaluated,
        "prediction_rows": len(prediction_records),
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Fit chronological NHL prop baseline models.")
    parser.add_argument("--features", default="data/processed/pregame_features.csv")
    parser.add_argument("--targets", default="data/processed/prediction_targets.csv")
    parser.add_argument("--predictions", default="data/processed/baseline_predictions.csv")
    parser.add_argument("--report", default="data/processed/baseline_model_report.json")
    parser.add_argument("--train-fraction", type=float, default=0.80)
    args = parser.parse_args()
    result = build_baseline_models(
        args.features, args.targets, args.predictions, args.report, args.train_fraction
    )
    print("Chronological baseline model build complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Model probabilities are experimental holdout estimates, not betting recommendations.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
