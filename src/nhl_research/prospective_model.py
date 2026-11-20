"""Leakage-safe prospective SOG model fitting and inference.

For each upcoming game date, fit one model per SOG target using only historical
rows with strictly earlier game dates. Save reproducible model artifacts and
timestamped prospective probabilities. This is research output, never a bet.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import sklearn
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .baseline_models import (
    MIN_CLASS_ROWS,
    MIN_TRAIN_ROWS,
    _feature_columns,
    _matrix,
    _read_csv,
)
from .prediction_targets import TARGETS
from .prospective_model_compatibility import (
    PROSPECTIVE_TO_HISTORICAL_ALIASES,
    _historical_model_schema,
    audit_prospective_model_compatibility,
)

MODEL_VERSION_PREFIX = "sog-logistic-v1"
SOG_LABELS = tuple(TARGETS["skaters"]["labels"])
PREDICTION_FIELDS = (
    "prediction_available_at_utc", "event_start_utc", "model_version",
    "game_id", "game_date", "player_id", "player_name", "target_label",
    "model_probability",
)
CANDIDATE_IDENTITY_FIELDS = (
    "game_id", "game_date", "season", "game_type", "player_id", "player_name",
    "team_abbrev", "opponent_abbrev", "venue",
)


def _sha256_files(*paths: str | Path) -> str:
    digest = hashlib.sha256()
    for path in paths:
        source = Path(path)
        digest.update(source.name.encode("utf-8"))
        with source.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()


def _candidate_matrix(row: dict[str, str], columns: list[str]) -> np.ndarray:
    reverse_aliases = {target: source for source, target in PROSPECTIVE_TO_HISTORICAL_ALIASES.items()}
    mapped = dict(row)
    for historical, prospective in reverse_aliases.items():
        if prospective in row:
            mapped[historical] = row[prospective]
    return _matrix([mapped], columns)


def _utc(value: str, field: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Prospective row {row_number}: invalid {field}.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Prospective row {row_number}: {field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _new_model() -> Pipeline:
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
        ("scaler", StandardScaler()),
        ("classifier", LogisticRegression(
            C=1.0, max_iter=1000, solver="lbfgs", random_state=17
        )),
    ])


def build_prospective_sog_models(
    historical_features_csv: str | Path,
    historical_targets_csv: str | Path,
    prospective_features_csv: str | Path,
    predictions_csv: str | Path,
    model_dir: str | Path,
    report_json: str | Path,
    compatibility_report_json: str | Path,
) -> dict[str, Any]:
    """Fit date-scoped SOG models and predict only confirmed prospective skaters."""
    compatibility = audit_prospective_model_compatibility(
        prospective_features_csv, compatibility_report_json
    )
    historical_headers, historical_rows = _read_csv(historical_features_csv)
    target_headers, target_rows = _read_csv(historical_targets_csv)
    prospective_headers, prospective_rows = _read_csv(prospective_features_csv)

    if len(historical_headers) != len(set(historical_headers)):
        raise ValueError("Historical training feature CSV contains duplicate column names.")
    actual_historical_columns = _feature_columns(historical_headers)
    expected_columns = _historical_model_schema()
    missing_features = sorted(set(expected_columns) - set(actual_historical_columns))
    extra_features = sorted(set(actual_historical_columns) - set(expected_columns))
    if missing_features or extra_features:
        raise ValueError(
            "Historical training feature schema does not match the audited prospective "
            f"SOG schema; missing={missing_features}; extra={extra_features}."
        )
    # CSV header order is not semantically meaningful: all training and
    # inference rows are dictionaries keyed by column name. Canonicalize both
    # matrices to the audited prospective schema after proving exact set equality.
    historical_columns = expected_columns
    required_labels = {f"label_{label}" for label in SOG_LABELS}
    missing_labels = sorted(required_labels - set(target_headers))
    if missing_labels:
        raise ValueError("Historical targets CSV missing columns: " + ", ".join(missing_labels))

    history_by_key: dict[tuple[str, str], dict[str, str]] = {}
    for number, row in enumerate(historical_rows, start=2):
        key = ((row.get("game_id") or "").strip(), (row.get("player_id") or "").strip())
        if not all(key) or key in history_by_key:
            raise ValueError(f"Historical feature row {number}: missing or duplicate player/game key.")
        try:
            date.fromisoformat(row["game_date"])
        except (ValueError, KeyError) as exc:
            raise ValueError(f"Historical feature row {number}: invalid game_date.") from exc
        history_by_key[key] = row

    targets_by_key: dict[tuple[str, str], dict[str, str]] = {}
    for number, row in enumerate(target_rows, start=2):
        key = ((row.get("game_id") or "").strip(), (row.get("player_id") or "").strip())
        if not all(key) or key in targets_by_key:
            raise ValueError(f"Historical target row {number}: missing or duplicate player/game key.")
        targets_by_key[key] = row
    if set(history_by_key) != set(targets_by_key):
        raise ValueError("Historical feature and target player/game keys do not match exactly.")

    required_candidate = set(CANDIDATE_IDENTITY_FIELDS) | {
        "position_group", "participation_status", "feature_cutoff_date_exclusive",
        "event_start_utc",
    }
    missing_candidate = sorted(required_candidate - set(prospective_headers))
    if missing_candidate:
        raise ValueError("Prospective features missing required fields: " + ", ".join(missing_candidate))

    seen_candidates: set[tuple[str, str]] = set()
    candidates_by_date: dict[str, list[dict[str, str]]] = {}
    unsupported_game_type_rows = 0
    for number, row in enumerate(prospective_rows, start=2):
        key = (row["game_id"].strip(), row["player_id"].strip())
        if not all(key) or key in seen_candidates:
            raise ValueError(f"Prospective row {number}: missing or duplicate player/game key.")
        seen_candidates.add(key)
        if row["position_group"] != "skaters" or row["participation_status"] != "CONFIRMED":
            raise ValueError(f"Prospective row {number}: only confirmed skaters are eligible.")
        if row["feature_cutoff_date_exclusive"] != row["game_date"]:
            raise ValueError(f"Prospective row {number}: feature cutoff must equal game date.")
        try:
            date.fromisoformat(row["game_date"])
        except ValueError as exc:
            raise ValueError(f"Prospective row {number}: invalid game_date.") from exc
        _utc(row["event_start_utc"], "event_start_utc", number)
        try:
            game_type = int(row["game_type"])
        except ValueError as exc:
            raise ValueError(f"Prospective row {number}: game_type must be an integer.") from exc
        # The validated SOG training and walk-forward datasets are regular-season
        # only (NHL game_type 2). Do not silently apply that model to playoffs or
        # preseason candidates.
        if game_type != 2:
            unsupported_game_type_rows += 1
            continue
        candidates_by_date.setdefault(row["game_date"], []).append(row)

    training_data_hash = _sha256_files(historical_features_csv, historical_targets_csv)
    output_predictions: list[dict[str, Any]] = []
    model_manifest: list[dict[str, Any]] = []
    date_reports: list[dict[str, Any]] = []
    model_root = Path(model_dir)
    model_root.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc)

    for game_date in sorted(candidates_by_date):
        cutoff = date.fromisoformat(game_date)
        train_rows = [
            row for row in historical_rows
            if date.fromisoformat(row["game_date"]) < cutoff
            and row.get("position_group") in {"forwards", "defense"}
            and row.get("game_type") == "2"
        ]
        target_date_report: dict[str, Any] = {
            "game_date": game_date,
            "training_cutoff_exclusive": game_date,
            "training_last_date": max((row["game_date"] for row in train_rows), default=None),
            "candidate_rows": len(candidates_by_date[game_date]),
            "targets": {},
        }
        for label in SOG_LABELS:
            label_column = f"label_{label}"
            eligible_train = [
                row for row in train_rows
                if (targets_by_key[(row["game_id"], row["player_id"])].get(label_column) or "").strip() in {"0", "1"}
            ]
            actual_train = np.asarray([
                int(targets_by_key[(row["game_id"], row["player_id"])][label_column])
                for row in eligible_train
            ], dtype=int)
            positives = int(actual_train.sum())
            negatives = int(len(actual_train) - positives)
            target_report: dict[str, Any] = {
                "training_rows": len(eligible_train),
                "training_positive": positives,
                "training_negative": negatives,
                "training_prevalence": float(actual_train.mean()) if len(actual_train) else None,
                "status": "SKIPPED",
                "reason": None,
            }
            if target_date_report["training_last_date"] and target_date_report["training_last_date"] >= game_date:
                raise ValueError("Training cutoff violation: a historical training row is not strictly prior.")
            if len(eligible_train) < MIN_TRAIN_ROWS:
                target_report["reason"] = "INSUFFICIENT_TRAIN_ROWS"
            elif min(positives, negatives) < MIN_CLASS_ROWS:
                target_report["reason"] = "INSUFFICIENT_CLASS_COUNTS"
            else:
                model = _new_model()
                model.fit(_matrix(eligible_train, historical_columns), actual_train)
                version_digest = hashlib.sha256(
                    f"{MODEL_VERSION_PREFIX}|{game_date}|{label}|{training_data_hash}|{sklearn.__version__}".encode("utf-8")
                ).hexdigest()[:16]
                model_version = f"{MODEL_VERSION_PREFIX}-{game_date.replace('-', '')}-{label}-{version_digest}"
                model_path = model_root / f"{model_version}.joblib"
                joblib.dump(model, model_path)
                model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
                target_report.update({
                    "status": "FITTED",
                    "model_version": model_version,
                    "model_file": model_path.name,
                    "model_sha256": model_hash,
                    "training_last_date": max(row["game_date"] for row in eligible_train),
                })
                model_manifest.append({
                    "model_version": model_version,
                    "target_label": label,
                    "game_date": game_date,
                    "training_cutoff_exclusive": game_date,
                    "training_last_date": max(row["game_date"] for row in eligible_train),
                    "training_rows": len(eligible_train),
                    "training_positive": positives,
                    "training_negative": negatives,
                    "training_prevalence": float(actual_train.mean()),
                    "feature_columns": historical_columns,
                    "feature_count": len(historical_columns),
                    "training_data_sha256": training_data_hash,
                    "model_sha256": model_hash,
                    "model_file": model_path.name,
                    "sklearn_version": sklearn.__version__,
                })
                target_report["status"] = "FITTED"
                for candidate in candidates_by_date[game_date]:
                    event_start = _utc(candidate["event_start_utc"], "event_start_utc", 2)
                    available_at = datetime.now(timezone.utc)
                    if available_at >= event_start:
                        target_report.setdefault("candidates_skipped_event_started", 0)
                        target_report["candidates_skipped_event_started"] += 1
                        continue
                    probability = float(model.predict_proba(
                        _candidate_matrix(candidate, historical_columns)
                    )[0, 1])
                    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
                        raise ValueError("Model produced a nonfinite or out-of-range probability.")
                    output_predictions.append({
                        "prediction_available_at_utc": available_at.isoformat(),
                        "event_start_utc": candidate["event_start_utc"],
                        "model_version": model_version,
                        "game_id": candidate["game_id"],
                        "game_date": candidate["game_date"],
                        "player_id": candidate["player_id"],
                        "player_name": candidate["player_name"],
                        "target_label": label,
                        "model_probability": probability,
                    })
            target_date_report["targets"][label] = target_report
        date_reports.append(target_date_report)

    prediction_path = Path(predictions_csv)
    prediction_path.parent.mkdir(parents=True, exist_ok=True)
    with prediction_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(PREDICTION_FIELDS))
        writer.writeheader()
        writer.writerows(output_predictions)

    manifest_path = model_root / "model_manifest.json"
    manifest_path.write_text(
        json.dumps({
            "model_family": MODEL_VERSION_PREFIX,
            "models": model_manifest,
            "feature_columns": historical_columns,
            "feature_count": len(historical_columns),
            "training_data_sha256": training_data_hash,
            "sklearn_version": sklearn.__version__,
            "calibration": "Not applied; prior forward-only evaluation did not improve overall proper scoring metrics.",
            "model_artifacts_are_research_only": True,
            "betting_status": "NO_BET",
        }, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    fitted_models = len(model_manifest)
    report = {
        "status": (
            "NO_ELIGIBLE_CANDIDATES" if not prospective_rows
            else "NO_SUPPORTED_CANDIDATES" if not candidates_by_date
            else "MODELS_FITTED" if fitted_models
            else "NO_MODELS_FITTED"
        ),
        "historical_feature_rows": len(historical_rows),
        "historical_target_rows": len(target_rows),
        "prospective_feature_rows": len(prospective_rows),
        "supported_regular_season_candidate_rows": sum(len(rows) for rows in candidates_by_date.values()),
        "unsupported_game_type_rows": unsupported_game_type_rows,
        "historical_model_feature_count": len(historical_columns),
        "prospective_model_feature_count": compatibility["historical_model_feature_count"],
        "training_data_sha256": training_data_hash,
        "model_count": fitted_models,
        "prediction_rows": len(output_predictions),
        "date_reports": date_reports,
        "model_manifest": str(manifest_path),
        "limitations": [
            "This model version is restricted to NHL regular-season game_type 2, matching its historical training and walk-forward validation data.",
            "Models are fitted only on labeled regular-season skater games with game_date strictly earlier than each upcoming game date.",
            "Each upcoming game date receives its own date-scoped model fits; no later-dated outcomes enter training.",
            "Raw logistic-regression probabilities are used; no calibration adjustment is applied.",
            "Historical boxscore-derived features do not prove historical pregame lineup or injury availability.",
            "Predictions are research outputs and are not evidence of positive expected value or profitability.",
            "No sportsbook price, closing-line value, execution cost, or parlay dependence is evaluated here.",
        ],
        "betting_status": "NO_BET",
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "prospective_feature_rows": len(prospective_rows),
        "supported_regular_season_candidate_rows": sum(len(rows) for rows in candidates_by_date.values()),
        "unsupported_game_type_rows": unsupported_game_type_rows,
        "model_count": fitted_models,
        "prediction_rows": len(output_predictions),
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Fit date-scoped prospective NHL SOG models.")
    parser.add_argument("--historical-features", default="data/processed/pregame_features.csv")
    parser.add_argument("--historical-targets", default="data/processed/prediction_targets.csv")
    parser.add_argument("--prospective-features", default="data/processed/prospective_player_features.csv")
    parser.add_argument("--predictions", default="data/processed/prospective_model_predictions.csv")
    parser.add_argument("--model-dir", default="data/processed/prospective_models")
    parser.add_argument("--report", default="data/processed/prospective_model_report.json")
    parser.add_argument("--compatibility-report", default="data/processed/prospective_model_compatibility_report.json")
    args = parser.parse_args()
    result = build_prospective_sog_models(
        args.historical_features, args.historical_targets, args.prospective_features,
        args.predictions, args.model_dir, args.report, args.compatibility_report,
    )
    print("Prospective SOG model build complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Prospective model outputs are research only; no betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
