"""Independent audit that prospective features and predictions obey the SOG eligibility gate."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ELIGIBILITY_FIELDS = (
    "game_id", "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
    "player_id", "player_name", "position_group", "participation_status",
    "sog_eligibility", "eligibility_reason",
)
FEATURE_FIELDS = (
    "feature_generated_at_utc", "player_observed_at_utc", "schedule_observed_at_utc",
    "event_start_utc", "game_date", "game_id", "player_id", "player_name",
    "team_abbrev", "opponent_abbrev", "position_group", "participation_status",
)
PREDICTION_FIELDS = (
    "prediction_available_at_utc", "event_start_utc", "game_id", "game_date",
    "player_id", "player_name", "target_label", "model_probability",
)
TARGETS = {"sog_2plus", "sog_3plus", "sog_4plus"}


def _read(path: str | Path, required: tuple[str, ...], label: str) -> list[dict[str, str]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"{label} CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(required) - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{label} CSV missing required columns: " + ", ".join(missing))
        if len(reader.fieldnames or []) != len(set(reader.fieldnames or [])):
            raise ValueError(f"{label} CSV contains duplicate column names.")
        return [{field: (row.get(field) or "").strip() for field in required} for row in reader]


def _utc(value: str, field: str, row: int) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"Row {row}: invalid {field}.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row}: {field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def audit_prospective_prediction_eligibility(
    eligibility_csv: str | Path,
    features_csv: str | Path,
    predictions_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    eligible_rows = _read(eligibility_csv, ELIGIBILITY_FIELDS, "Eligibility")
    feature_rows = _read(features_csv, FEATURE_FIELDS, "Prospective features")
    prediction_rows = _read(predictions_csv, PREDICTION_FIELDS, "Prospective predictions")

    gate: dict[tuple[str, str], dict[str, str]] = {}
    for n, row in enumerate(eligible_rows, 2):
        if not all(row.values()):
            raise ValueError(f"Eligibility row {n}: required fields must be populated.")
        key = (row["game_id"], row["player_id"])
        if key in gate:
            raise ValueError(f"Eligibility row {n}: duplicate game/player key.")
        if not row["game_id"].isdigit() or not row["player_id"].isdigit():
            raise ValueError(f"Eligibility row {n}: game_id/player_id must be numeric.")
        _utc(row["event_start_utc"], "eligibility event_start_utc", n)
        if row["sog_eligibility"] == "ELIGIBLE":
            if row["eligibility_reason"] != "ELIGIBLE_CONFIRMED_SKATER" or row["position_group"].lower() != "skaters" or row["participation_status"].upper() != "CONFIRMED":
                raise ValueError(f"Eligibility row {n}: inconsistent eligible-skater gate fields.")
        elif row["eligibility_reason"] == "ELIGIBLE_CONFIRMED_SKATER":
            raise ValueError(f"Eligibility row {n}: excluded row carries an eligible reason.")
        gate[key] = row

    features: dict[tuple[str, str], dict[str, str]] = {}
    errors: list[str] = []
    for n, row in enumerate(feature_rows, 2):
        if not all(row.values()):
            errors.append(f"FEATURE_ROW_{n}_MISSING_REQUIRED_IDENTITY_OR_TIMESTAMP")
            continue
        key = (row["game_id"], row["player_id"])
        if key in features:
            errors.append(f"FEATURE_ROW_{n}_DUPLICATE_GAME_PLAYER_KEY")
            continue
        features[key] = row
        approved = gate.get(key)
        if approved is None:
            errors.append(f"FEATURE_ROW_{n}_NO_ELIGIBILITY_RECORD")
            continue
        if approved["sog_eligibility"] != "ELIGIBLE" or approved["eligibility_reason"] != "ELIGIBLE_CONFIRMED_SKATER":
            errors.append(f"FEATURE_ROW_{n}_PLAYER_NOT_ELIGIBLE")
            continue
        for field in ("game_date", "event_start_utc", "player_name", "team_abbrev", "opponent_abbrev", "position_group", "participation_status"):
            if row[field].casefold() != approved[field].casefold():
                errors.append(f"FEATURE_ROW_{n}_{field.upper()}_MISMATCH")
        try:
            datetime.strptime(row["game_date"], "%Y-%m-%d")
        except ValueError:
            errors.append(f"FEATURE_ROW_{n}_INVALID_GAME_DATE")
        if row["position_group"].lower() != "skaters" or row["participation_status"].upper() != "CONFIRMED":
            errors.append(f"FEATURE_ROW_{n}_NOT_CONFIRMED_SKATER")
        event = _utc(row["event_start_utc"], "feature event_start_utc", n)
        generated = _utc(row["feature_generated_at_utc"], "feature_generated_at_utc", n)
        player_observed = _utc(row["player_observed_at_utc"], "player_observed_at_utc", n)
        schedule_observed = _utc(row["schedule_observed_at_utc"], "schedule_observed_at_utc", n)
        if generated >= event:
            errors.append(f"FEATURE_ROW_{n}_FEATURE_GENERATED_AT_UTC_NOT_PRE_EVENT")
        if player_observed >= event:
            errors.append(f"FEATURE_ROW_{n}_PLAYER_OBSERVED_AT_UTC_NOT_PRE_EVENT")
        if schedule_observed >= event:
            errors.append(f"FEATURE_ROW_{n}_SCHEDULE_OBSERVED_AT_UTC_NOT_PRE_EVENT")
        if player_observed > generated:
            errors.append(f"FEATURE_ROW_{n}_PLAYER_SOURCE_AFTER_FEATURE_GENERATION")
        if schedule_observed > generated:
            errors.append(f"FEATURE_ROW_{n}_SCHEDULE_SOURCE_AFTER_FEATURE_GENERATION")

    seen_predictions: set[tuple[str, str, str]] = set()
    for n, row in enumerate(prediction_rows, 2):
        if not all(row.values()):
            errors.append(f"PREDICTION_ROW_{n}_MISSING_REQUIRED_FIELD")
            continue
        key = (row["game_id"], row["player_id"])
        feature = features.get(key)
        if feature is None:
            errors.append(f"PREDICTION_ROW_{n}_NO_MATCHING_FEATURE_ROW")
            continue
        approved = gate.get(key)
        if approved is None or approved["sog_eligibility"] != "ELIGIBLE" or approved["eligibility_reason"] != "ELIGIBLE_CONFIRMED_SKATER":
            errors.append(f"PREDICTION_ROW_{n}_PLAYER_NOT_ELIGIBLE")
        if row["game_date"] != feature["game_date"] or row["event_start_utc"] != feature["event_start_utc"] or row["player_name"].casefold() != feature["player_name"].casefold():
            errors.append(f"PREDICTION_ROW_{n}_FEATURE_IDENTITY_OR_EVENT_MISMATCH")
        if row["event_start_utc"] != approved["event_start_utc"] if approved else True:
            errors.append(f"PREDICTION_ROW_{n}_ELIGIBILITY_EVENT_MISMATCH")
        if row["target_label"] not in TARGETS:
            errors.append(f"PREDICTION_ROW_{n}_UNSUPPORTED_TARGET")
        pred_key = (row["game_id"], row["player_id"], row["target_label"])
        if pred_key in seen_predictions:
            errors.append(f"PREDICTION_ROW_{n}_DUPLICATE_PLAYER_GAME_TARGET")
        seen_predictions.add(pred_key)
        event = _utc(row["event_start_utc"], "prediction event_start_utc", n)
        available = _utc(row["prediction_available_at_utc"], "prediction_available_at_utc", n)
        if available >= event:
            errors.append(f"PREDICTION_ROW_{n}_PREDICTION_NOT_PRE_EVENT")
        try:
            feature_generated = _utc(feature["feature_generated_at_utc"], "feature_generated_at_utc", n)
            if available < feature_generated:
                errors.append(f"PREDICTION_ROW_{n}_PREDICTION_PRECEDES_FEATURE_GENERATION")
        except ValueError:
            errors.append(f"PREDICTION_ROW_{n}_INVALID_MATCHED_FEATURE_TIMESTAMP")
        try:
            probability = float(row["model_probability"])
        except ValueError:
            probability = float("nan")
        if not 0.0 <= probability <= 1.0:
            errors.append(f"PREDICTION_ROW_{n}_INVALID_PROBABILITY")

    report = {
        "eligibility_rows": len(eligible_rows),
        "eligible_rows": sum(r["sog_eligibility"] == "ELIGIBLE" for r in eligible_rows),
        "excluded_rows": sum(r["sog_eligibility"] != "ELIGIBLE" for r in eligible_rows),
        "feature_rows_checked": len(feature_rows),
        "prediction_rows_checked": len(prediction_rows),
        "errors": errors,
        "status": "FAILED" if errors else "PASSED",
        "betting_status": "NO_BET",
        "permanent_ledger_modified": False,
        "controls": [
            "Every prospective feature must match an ELIGIBLE row by exact game_id/player_id.",
            "Feature identity, event, confirmed-skater status, and source timestamps are checked against eligibility.",
            "Every prediction must match a prospective feature and eligible evidence row.",
            "Feature source observations must not postdate feature generation; all feature and prediction timestamps must precede event start.",
            "Predictions must not predate their matched feature generation and must use a supported SOG target with a probability in [0,1].",
            "Eligibility gate fields must be internally consistent; duplicate keys and identity mismatches fail closed.",
            "This audit does not create, promote, or authorize bets; NO_BET remains in force.",
        ],
    }
    target = Path(report_json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if errors:
        raise ValueError("Prospective eligibility audit failed: " + "; ".join(errors[:10]))
    return {
        "eligibility_rows": len(eligible_rows),
        "feature_rows_checked": len(feature_rows),
        "prediction_rows_checked": len(prediction_rows),
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Independently audit eligibility lineage for prospective SOG features and predictions.")
    parser.add_argument("--eligibility", default="data/processed/player_slate_eligibility.csv")
    parser.add_argument("--features", default="data/processed/prospective_player_features.csv")
    parser.add_argument("--predictions", default="data/processed/prospective_model_predictions.csv")
    parser.add_argument("--report", default="data/processed/prospective_prediction_eligibility_report.json")
    args = parser.parse_args()
    result = audit_prospective_prediction_eligibility(args.eligibility, args.features, args.predictions, args.report)
    print("Prospective feature/prediction eligibility audit complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
