"""Forward-only Platt calibration diagnostics for NHL walk-forward predictions.

Calibration for a test fold is fitted only on out-of-fold predictions from
strictly earlier folds. The first fold is a calibration seed and is never
included in calibrated evaluation metrics. Skater SOG targets are calibrated;
goalie saves remain monitoring-only.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression

from .baseline_models import MIN_CLASS_ROWS, MIN_TRAIN_ROWS, _metrics
from .prediction_targets import TARGETS

SKATER_LABELS = ("sog_2plus", "sog_3plus", "sog_4plus")
RELIABILITY_BINS = 10


def _read_predictions(path: str | Path) -> list[dict[str, str]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Required walk-forward predictions CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"target_label", "fold", "actual", "model_probability", "game_date", "game_id", "player_id"}
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Walk-forward predictions CSV is missing columns: " + ", ".join(missing))
        return list(reader)


def _probability(value: str, row_number: int) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid model probability at row {row_number}.") from exc
    if not math.isfinite(result) or not 0.0 <= result <= 1.0:
        raise ValueError(f"Model probability must be finite and within [0, 1] at row {row_number}.")
    return result


def _reliability(actual: np.ndarray, predicted: np.ndarray) -> dict[str, Any]:
    bins: list[dict[str, Any]] = []
    edges = np.linspace(0.0, 1.0, RELIABILITY_BINS + 1)
    weighted_error = 0.0
    max_error = 0.0
    for index in range(RELIABILITY_BINS):
        lower, upper = float(edges[index]), float(edges[index + 1])
        mask = (predicted >= lower) & ((predicted < upper) if index < RELIABILITY_BINS - 1 else (predicted <= upper))
        count = int(mask.sum())
        entry: dict[str, Any] = {
            "bin": index + 1,
            "lower_bound_inclusive": lower,
            "upper_bound_exclusive": upper if index < RELIABILITY_BINS - 1 else None,
            "sample_count": count,
            "mean_predicted_probability": None,
            "observed_hit_rate": None,
            "absolute_calibration_error": None,
        }
        if count:
            mean_predicted = float(predicted[mask].mean())
            observed = float(actual[mask].mean())
            error = abs(mean_predicted - observed)
            entry.update({
                "mean_predicted_probability": mean_predicted,
                "observed_hit_rate": observed,
                "absolute_calibration_error": error,
            })
            weighted_error += count / len(actual) * error
            max_error = max(max_error, error)
        bins.append(entry)
    return {
        "rows": int(len(actual)),
        "expected_calibration_error": float(weighted_error) if len(actual) else None,
        "maximum_bin_calibration_error": float(max_error) if len(actual) else None,
        "bins": bins,
    }


def _logit(probabilities: np.ndarray) -> np.ndarray:
    clipped = np.clip(probabilities, 1e-6, 1.0 - 1e-6)
    return np.log(clipped / (1.0 - clipped)).reshape(-1, 1)


def build_probability_calibration(
    predictions_csv: str | Path,
    calibrated_predictions_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    """Evaluate forward-only Platt calibration on walk-forward SOG predictions."""
    rows = _read_predictions(predictions_csv)
    parsed: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for row_number, row in enumerate(rows, start=2):
        label = (row.get("target_label") or "").strip()
        if label not in {name for spec in TARGETS.values() for name in spec["labels"]}:
            raise ValueError(f"Unknown target_label at row {row_number}: {label!r}")
        try:
            fold = int(row["fold"])
            actual = int(row["actual"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid fold or actual label at row {row_number}.") from exc
        if fold < 1 or actual not in (0, 1):
            raise ValueError(f"Fold must be positive and actual must be binary at row {row_number}.")
        probability = _probability(row["model_probability"], row_number)
        key = (label, row["game_id"], row["player_id"])
        if not all(key) or key in seen:
            raise ValueError(f"Missing or duplicate target/player-game key at row {row_number}.")
        seen.add(key)
        parsed.append({**row, "target_label": label, "fold": fold, "actual_int": actual, "raw_probability": probability})

    output_rows: list[dict[str, Any]] = []
    report_targets: dict[str, Any] = {}
    all_labels = [name for spec in TARGETS.values() for name in spec["labels"]]
    for label in all_labels:
        target_rows = [row for row in parsed if row["target_label"] == label]
        folds = sorted({row["fold"] for row in target_rows})
        actual_all = np.asarray([row["actual_int"] for row in target_rows], dtype=int)
        raw_all = np.asarray([row["raw_probability"] for row in target_rows], dtype=float)
        raw_diagnostics = _reliability(actual_all, raw_all) if len(target_rows) else _reliability(np.asarray([], dtype=int), np.asarray([], dtype=float))
        if label not in SKATER_LABELS:
            report_targets[label] = {
                "family": "goalies",
                "status": "MONITORING_ONLY_NOT_CALIBRATED",
                "raw_out_of_fold_metrics": _metrics(actual_all, raw_all) if len(target_rows) else None,
                "raw_reliability": raw_diagnostics,
                "calibration_reason": "Goalie-save models remain monitoring-only because prior walk-forward performance did not beat the prevalence benchmark consistently.",
                "calibrated_evaluation": None,
            }
            for row in target_rows:
                output_rows.append({
                    "target_label": label, "fold": row["fold"], "game_id": row["game_id"],
                    "game_date": row["game_date"], "player_id": row["player_id"], "actual": row["actual_int"],
                    "raw_probability": row["raw_probability"], "calibrated_probability": "",
                    "calibration_training_rows": 0, "calibration_training_last_fold": "",
                    "calibration_status": "MONITORING_ONLY",
                })
            continue

        fold_reports: list[dict[str, Any]] = []
        calibrated_eval_actual: list[int] = []
        calibrated_eval_raw: list[float] = []
        calibrated_eval_values: list[float] = []
        calibrated_eval_prevalence: list[float] = []
        for fold in folds:
            training = [row for row in target_rows if row["fold"] < fold]
            testing = [row for row in target_rows if row["fold"] == fold]
            entry: dict[str, Any] = {
                "fold": fold,
                "calibration_training_folds": sorted({row["fold"] for row in training}),
                "calibration_training_rows": len(training),
                "test_rows": len(testing),
                "status": "SKIPPED",
                "reason": None,
                "raw_metrics": None,
                "calibrated_metrics": None,
                "prior_oof_prevalence_benchmark": None,
                "raw_reliability": None,
                "calibrated_reliability": None,
            }
            calibrated_by_key: dict[tuple[str, str, str], float] = {}
            if not training:
                entry["reason"] = "First evaluated fold is reserved as calibration training seed; no earlier OOF predictions exist."
            else:
                train_actual = np.asarray([row["actual_int"] for row in training], dtype=int)
                train_probability = np.asarray([row["raw_probability"] for row in training], dtype=float)
                positives, negatives = int(train_actual.sum()), int(len(train_actual) - train_actual.sum())
                if len(training) < MIN_TRAIN_ROWS or min(positives, negatives) < MIN_CLASS_ROWS:
                    entry["reason"] = "Insufficient earlier out-of-fold calibration rows or class diversity."
                elif not testing:
                    entry["reason"] = "No predictions available for this fold."
                else:
                    calibrator = LogisticRegression(C=1e6, max_iter=1000, solver="lbfgs", random_state=17)
                    calibrator.fit(_logit(train_probability), train_actual)
                    test_actual = np.asarray([row["actual_int"] for row in testing], dtype=int)
                    test_raw = np.asarray([row["raw_probability"] for row in testing], dtype=float)
                    test_calibrated = calibrator.predict_proba(_logit(test_raw))[:, 1]
                    prior_prevalence = float(train_actual.mean())
                    test_benchmark = np.full(len(test_actual), prior_prevalence, dtype=float)
                    entry.update({
                        "status": "EVALUATED",
                        "reason": None,
                        "raw_metrics": _metrics(test_actual, test_raw),
                        "calibrated_metrics": _metrics(test_actual, test_calibrated),
                        "prior_oof_prevalence_benchmark": {
                            "training_prevalence": prior_prevalence,
                            **_metrics(test_actual, test_benchmark),
                        },
                        "raw_reliability": _reliability(test_actual, test_raw),
                        "calibrated_reliability": _reliability(test_actual, test_calibrated),
                    })
                    for row, value in zip(testing, test_calibrated):
                        calibrated_by_key[(label, row["game_id"], row["player_id"])] = float(value)
                    calibrated_eval_actual.extend(test_actual.tolist())
                    calibrated_eval_raw.extend(test_raw.tolist())
                    calibrated_eval_values.extend(test_calibrated.tolist())
                    calibrated_eval_prevalence.extend(test_benchmark.tolist())
            fold_reports.append(entry)
            for row in testing:
                key = (label, row["game_id"], row["player_id"])
                value = calibrated_by_key.get(key)
                output_rows.append({
                    "target_label": label, "fold": fold, "game_id": row["game_id"],
                    "game_date": row["game_date"], "player_id": row["player_id"], "actual": row["actual_int"],
                    "raw_probability": row["raw_probability"],
                    "calibrated_probability": "" if value is None else value,
                    "calibration_training_rows": len(training),
                    "calibration_training_last_fold": max((item["fold"] for item in training), default=""),
                    "calibration_status": "CALIBRATED" if value is not None else "SKIPPED",
                })

        eval_actual = np.asarray(calibrated_eval_actual, dtype=int)
        eval_raw = np.asarray(calibrated_eval_raw, dtype=float)
        eval_calibrated = np.asarray(calibrated_eval_values, dtype=float)
        eval_benchmark = np.asarray(calibrated_eval_prevalence, dtype=float)
        report_targets[label] = {
            "family": "skaters",
            "status": "EVALUATED" if len(eval_actual) else "SKIPPED",
            "calibration_method": "Platt scaling (logistic regression on clipped logit of raw probability)",
            "fit_policy": "For each test fold, fit only on raw out-of-fold predictions and outcomes from strictly earlier folds; never fit on the fold being evaluated.",
            "seed_fold": min(folds) if folds else None,
            "evaluated_calibration_folds": sum(item["status"] == "EVALUATED" for item in fold_reports),
            "folds": fold_reports,
            "raw_out_of_fold_metrics_all_folds": _metrics(actual_all, raw_all) if len(target_rows) else None,
            "raw_reliability_all_folds": raw_diagnostics,
            "forward_only_evaluation": {
                "rows": int(len(eval_actual)),
                "raw_metrics": _metrics(eval_actual, eval_raw) if len(eval_actual) else None,
                "calibrated_metrics": _metrics(eval_actual, eval_calibrated) if len(eval_actual) else None,
                "prior_oof_prevalence_benchmark": _metrics(eval_actual, eval_benchmark) if len(eval_actual) else None,
                "raw_reliability": _reliability(eval_actual, eval_raw),
                "calibrated_reliability": _reliability(eval_actual, eval_calibrated),
                "calibration_brier_improvement_vs_raw": (
                    float(_metrics(eval_actual, eval_raw)["brier_score"] - _metrics(eval_actual, eval_calibrated)["brier_score"])
                    if len(eval_actual) else None
                ),
                "calibration_log_loss_improvement_vs_raw": (
                    float(_metrics(eval_actual, eval_raw)["log_loss"] - _metrics(eval_actual, eval_calibrated)["log_loss"])
                    if len(eval_actual) else None
                ),
            },
        }

    output_path = Path(calibrated_predictions_csv)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["target_label", "fold", "game_id", "game_date", "player_id", "actual", "raw_probability",
              "calibrated_probability", "calibration_training_rows", "calibration_training_last_fold", "calibration_status"]
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(output_rows)

    report = {
        "method": "forward-only Platt scaling on walk-forward out-of-fold predictions",
        "reliability_bins": RELIABILITY_BINS,
        "minimum_calibration_training_rows": MIN_TRAIN_ROWS,
        "minimum_examples_per_calibration_class": MIN_CLASS_ROWS,
        "calibration_evaluation_policy": "A fold's calibrator uses only predictions/outcomes from earlier folds; first fold is seed-only and excluded from calibrated evaluation.",
        "targets": report_targets,
        "calibrated_prediction_rows": sum(row["calibration_status"] == "CALIBRATED" for row in output_rows),
        "betting_status": "NO_BET",
        "limitations": [
            "Calibration is evaluated only on later folds than those used to fit each calibrator; first fold is a seed and not part of calibrated evaluation.",
            "Only skater shots-on-goal targets are calibrated. Goalie saves remain monitoring-only.",
            "Platt scaling is a simple first calibration method; calibration may vary over time and by player or market.",
            "Reliability bins and expected calibration error are sample-dependent diagnostics, not proof of calibration or profitability.",
            "No sportsbook odds, closing-line value, expected value, or historical pregame lineup/injury/market snapshots are available in this evaluation.",
            "This process does not authorize betting; the system remains NO_BET.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "target_count": len(all_labels),
        "calibrated_target_count": sum(report_targets[label]["status"] == "EVALUATED" for label in SKATER_LABELS),
        "calibrated_prediction_rows": report["calibrated_prediction_rows"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate forward-only calibration of NHL walk-forward predictions.")
    parser.add_argument("--predictions", default="data/processed/walk_forward_predictions.csv")
    parser.add_argument("--calibrated-predictions", default="data/processed/calibrated_predictions.csv")
    parser.add_argument("--report", default="data/processed/calibration_report.json")
    args = parser.parse_args()
    result = build_probability_calibration(args.predictions, args.calibrated_predictions, args.report)
    print("Forward-only probability calibration complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Calibrated probabilities are experimental research estimates, not betting recommendations.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
