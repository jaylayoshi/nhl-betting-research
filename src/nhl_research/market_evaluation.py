"""Compare timestamp-eligible pregame SOG probabilities with audited sportsbook prices.

Predictions must be generated and recorded before the odds observation. Historical
walk-forward predictions are not accepted as a substitute for prospective forecasts.
This module is an evaluation layer only and never qualifies a bet.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PREDICTION_FIELDS = (
    "prediction_available_at_utc", "event_start_utc", "model_version",
    "game_id", "game_date", "player_id", "player_name", "target_label",
    "model_probability",
)
TARGET_BY_LINE = {1.5: "sog_2plus", 2.5: "sog_3plus", 3.5: "sog_4plus"}


def _utc(value: str, field: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: {field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {field} must explicitly use UTC (Z or +00:00).")
    return parsed.astimezone(timezone.utc)


def _read_csv(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def compare_market_to_predictions(
    odds_csv: str | Path,
    predictions_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    """Join exact SOG lines and calculate market edge and unit-stake expected value."""
    odds_headers, odds_rows = _read_csv(odds_csv)
    prediction_headers, prediction_rows = _read_csv(predictions_csv)
    odds_required = {
        "observed_at_utc", "event_start_utc", "sportsbook", "game_id", "game_date",
        "player_id", "player_name", "market_type", "line", "side", "american_odds",
        "decimal_odds", "implied_probability", "no_vig_probability",
        "captured_at_utc", "quote_age_seconds", "freshness_tier",
    }
    missing_odds = sorted(odds_required - set(odds_headers))
    if missing_odds:
        raise ValueError("Audited odds CSV is missing columns: " + ", ".join(missing_odds))
    missing_predictions = sorted(set(PREDICTION_FIELDS) - set(prediction_headers))
    if missing_predictions:
        raise ValueError("Prospective prediction CSV is missing columns: " + ", ".join(missing_predictions))

    predictions: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row_number, row in enumerate(prediction_rows, start=2):
        if not all((row.get(field) or "").strip() for field in PREDICTION_FIELDS):
            raise ValueError(f"Prediction row {row_number}: all required fields must be populated.")
        available = _utc(row["prediction_available_at_utc"], "prediction_available_at_utc", row_number)
        event_start = _utc(row["event_start_utc"], "event_start_utc", row_number)
        if available >= event_start:
            raise ValueError(f"Prediction row {row_number}: prediction must be available before event start.")
        try:
            probability = float(row["model_probability"])
        except ValueError as exc:
            raise ValueError(f"Prediction row {row_number}: model_probability must be numeric.") from exc
        if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
            raise ValueError(f"Prediction row {row_number}: model_probability must be between 0 and 1.")
        label = row["target_label"].strip()
        if label not in {"sog_2plus", "sog_3plus", "sog_4plus"}:
            raise ValueError(f"Prediction row {row_number}: only SOG targets are supported.")
        key = (row["game_id"].strip(), row["player_id"].strip(), label)
        if key in predictions:
            raise ValueError(f"Prediction row {row_number}: duplicate game/player/target prediction.")
        predictions[key] = {
            **row,
            "_available": available,
            "_event_start": event_start,
            "_probability": probability,
        }

    output_rows: list[dict[str, Any]] = []
    counts = {
        "odds_rows": len(odds_rows), "matched_eligible_rows": 0,
        "missing_prediction_rows": 0, "prediction_after_odds_rows": 0,
        "event_time_mismatch_rows": 0, "unsupported_market_or_line_rows": 0,
        "positive_expected_value_rows": 0, "rows_with_no_vig_comparison": 0,
        "fresh_quote_rows_considered": 0, "aged_quote_rows_excluded": 0,
        "stale_quote_rows_excluded": 0, "not_assessed_quote_rows_excluded": 0,
        "missing_no_vig_market_rows_excluded": 0,
    }
    for row_number, odds in enumerate(odds_rows, start=2):
        freshness = (odds.get("freshness_tier") or "").strip().upper()
        if freshness == "AGED":
            counts["aged_quote_rows_excluded"] += 1
            continue
        if freshness == "STALE":
            counts["stale_quote_rows_excluded"] += 1
            continue
        if freshness != "FRESH":
            counts["not_assessed_quote_rows_excluded"] += 1
            continue
        counts["fresh_quote_rows_considered"] += 1
        if not (odds.get("no_vig_probability") or "").strip():
            counts["missing_no_vig_market_rows_excluded"] += 1
            continue
        if odds["market_type"] != "player_sog":
            counts["unsupported_market_or_line_rows"] += 1
            continue
        try:
            line = float(odds["line"])
        except ValueError as exc:
            raise ValueError(f"Odds row {row_number}: line must be numeric.") from exc
        label = TARGET_BY_LINE.get(line)
        if label is None:
            counts["unsupported_market_or_line_rows"] += 1
            continue
        key = (odds["game_id"].strip(), odds["player_id"].strip(), label)
        prediction = predictions.get(key)
        if prediction is None:
            counts["missing_prediction_rows"] += 1
            continue
        observed = _utc(odds["observed_at_utc"], "observed_at_utc", row_number)
        event_start = _utc(odds["event_start_utc"], "event_start_utc", row_number)
        if prediction["_event_start"] != event_start:
            counts["event_time_mismatch_rows"] += 1
            continue
        if prediction["_available"] > observed:
            counts["prediction_after_odds_rows"] += 1
            continue
        over_probability = prediction["_probability"]
        side = odds["side"].strip().upper()
        if side not in {"OVER", "UNDER"}:
            raise ValueError(f"Odds row {row_number}: side must be OVER or UNDER.")
        model_probability = over_probability if side == "OVER" else 1.0 - over_probability
        decimal_odds = float(odds["decimal_odds"])
        raw_market_probability = float(odds["implied_probability"])
        no_vig = (odds.get("no_vig_probability") or "").strip()
        no_vig_probability = float(no_vig) if no_vig else None
        expected_value = model_probability * decimal_odds - 1.0
        output_rows.append({
            "observed_at_utc": odds["observed_at_utc"],
            "captured_at_utc": odds["captured_at_utc"],
            "quote_age_seconds": odds["quote_age_seconds"],
            "freshness_tier": freshness,
            "prediction_available_at_utc": prediction["prediction_available_at_utc"],
            "event_start_utc": odds["event_start_utc"],
            "sportsbook": odds["sportsbook"],
            "game_id": odds["game_id"],
            "game_date": odds["game_date"],
            "player_id": odds["player_id"],
            "player_name": odds["player_name"],
            "market_type": "player_sog",
            "line": line,
            "side": side,
            "target_label": label,
            "model_version": prediction["model_version"],
            "model_probability": model_probability,
            "raw_market_implied_probability": raw_market_probability,
            "no_vig_market_probability": "" if no_vig_probability is None else no_vig_probability,
            "model_edge_vs_raw_market": model_probability - raw_market_probability,
            "model_edge_vs_no_vig": "" if no_vig_probability is None else model_probability - no_vig_probability,
            "american_odds": odds["american_odds"],
            "decimal_odds": decimal_odds,
            "expected_value_per_unit": expected_value,
            "evaluation_status": "RESEARCH_ONLY_NOT_A_BET",
        })
        counts["matched_eligible_rows"] += 1
        counts["positive_expected_value_rows"] += int(expected_value > 0)
        counts["rows_with_no_vig_comparison"] += int(no_vig_probability is not None)

    output_fields = [
        "observed_at_utc", "captured_at_utc", "quote_age_seconds", "freshness_tier",
        "prediction_available_at_utc", "event_start_utc",
        "sportsbook", "game_id", "game_date", "player_id", "player_name",
        "market_type", "line", "side", "target_label", "model_version",
        "model_probability", "raw_market_implied_probability",
        "no_vig_market_probability", "model_edge_vs_raw_market",
        "model_edge_vs_no_vig", "american_odds", "decimal_odds",
        "expected_value_per_unit", "evaluation_status",
    ]
    output = Path(output_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=output_fields)
        writer.writeheader()
        writer.writerows(output_rows)

    report = {
        **counts,
        "status": "COMPARISONS_AVAILABLE" if output_rows else "NO_ELIGIBLE_COMPARISONS",
        "betting_status": "NO_BET",
        "expected_value_definition": "model_probability_for_offered_side * decimal_odds - 1.0 unit stake",
        "target_line_mapping": {"OVER 1.5": "sog_2plus", "OVER 2.5": "sog_3plus", "OVER 3.5": "sog_4plus"},
        "limitations": [
            "Only exact player_id, game_id, SOG market, and supported half-point line mappings are evaluated.",
            "Only FRESH quotes (at most 1 hour old at capture) with a complete two-way no-vig market are eligible for model comparison; AGED, STALE, and NOT_ASSESSED quotes are excluded.",
            "A prediction must have an explicit UTC availability timestamp no later than the odds observation and must match the exact event start.",
            "Historical walk-forward predictions are retrospective validation records and are not eligible prospective predictions.",
            "Under probability is the complement of the matching over probability; supported half-point lines have no push outcome.",
            "Expected value is a model estimate before any additional execution costs and is not proof of a profitable edge.",
            "Positive expected value rows are diagnostics only; no bet is qualified and no parlay is generated.",
            "Closing-line value is not calculated because closing observations are not explicitly identified.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        **counts,
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare prospective SOG probabilities with audited sportsbook odds.")
    parser.add_argument("--odds", default="data/processed/market_odds_audited.csv")
    parser.add_argument("--predictions", default="data/market/pregame_model_predictions.csv")
    parser.add_argument("--output", default="data/processed/market_model_comparisons.csv")
    parser.add_argument("--report", default="data/processed/market_model_comparison_report.json")
    args = parser.parse_args()
    result = compare_market_to_predictions(args.odds, args.predictions, args.output, args.report)
    print("Model-versus-market evaluation complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Comparisons are research diagnostics only; no betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
