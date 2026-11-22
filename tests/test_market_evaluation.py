import csv
import json

import pytest

from nhl_research.market_evaluation import compare_market_to_predictions


ODDS_FIELDS = [
    "observed_at_utc", "event_start_utc", "sportsbook", "game_id", "game_date",
    "player_id", "player_name", "market_type", "line", "side", "american_odds",
    "decimal_odds", "implied_probability", "no_vig_probability",
    "captured_at_utc", "quote_age_seconds", "freshness_tier",
]
PREDICTION_FIELDS = [
    "prediction_available_at_utc", "event_start_utc", "model_version",
    "game_id", "game_date", "player_id", "player_name", "target_label",
    "model_probability",
]


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _odds(side="OVER", line="2.5", observed="2026-11-20T18:00:00Z", no_vig="0.5"):
    return {
        "observed_at_utc": observed, "event_start_utc": "2026-11-20T23:00:00Z",
        "sportsbook": "Bet365", "game_id": "2026020301", "game_date": "2026-11-20",
        "player_id": "8478402", "player_name": "Example Player", "market_type": "player_sog",
        "line": line, "side": side, "american_odds": "-110", "decimal_odds": "1.9090909090909092",
        "implied_probability": "0.5238095238095238", "no_vig_probability": no_vig,
        "captured_at_utc": "2026-11-20T18:05:00Z", "quote_age_seconds": "300",
        "freshness_tier": "FRESH",
    }


def _prediction(available="2026-11-20T17:00:00Z", probability="0.60", label="sog_3plus"):
    return {
        "prediction_available_at_utc": available, "event_start_utc": "2026-11-20T23:00:00Z",
        "model_version": "sog-baseline-v1", "game_id": "2026020301",
        "game_date": "2026-11-20", "player_id": "8478402",
        "player_name": "Example Player", "target_label": label, "model_probability": probability,
    }


def test_matches_exact_sog_line_and_calculates_over_expected_value(tmp_path):
    odds = tmp_path / "odds.csv"
    predictions = tmp_path / "predictions.csv"
    output = tmp_path / "comparisons.csv"
    report_path = tmp_path / "report.json"
    _write(odds, ODDS_FIELDS, [_odds()])
    _write(predictions, PREDICTION_FIELDS, [_prediction()])

    result = compare_market_to_predictions(odds, predictions, output, report_path)
    with output.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert result["matched_eligible_rows"] == 1
    assert float(row["model_probability"]) == pytest.approx(0.60)
    assert float(row["model_edge_vs_no_vig"]) == pytest.approx(0.10)
    assert float(row["expected_value_per_unit"]) == pytest.approx(0.14545454545)
    assert report["betting_status"] == "NO_BET"


def test_under_probability_is_complement_and_no_vig_can_be_missing(tmp_path):
    odds = tmp_path / "odds.csv"
    predictions = tmp_path / "predictions.csv"
    output = tmp_path / "comparisons.csv"
    _write(odds, ODDS_FIELDS, [_odds(side="UNDER", no_vig="0.5")])
    _write(predictions, PREDICTION_FIELDS, [_prediction(probability="0.60")])

    compare_market_to_predictions(odds, predictions, output, tmp_path / "report.json")
    with output.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert float(row["model_probability"]) == pytest.approx(0.40)
    assert float(row["model_edge_vs_no_vig"]) == pytest.approx(-0.10)


def test_rejects_prediction_recorded_after_odds_observation(tmp_path):
    odds = tmp_path / "odds.csv"
    predictions = tmp_path / "predictions.csv"
    _write(odds, ODDS_FIELDS, [_odds(observed="2026-11-20T16:00:00Z")])
    _write(predictions, PREDICTION_FIELDS, [_prediction(available="2026-11-20T17:00:00Z")])

    result = compare_market_to_predictions(odds, predictions, tmp_path / "out.csv", tmp_path / "report.json")
    assert result["matched_eligible_rows"] == 0
    assert result["prediction_after_odds_rows"] == 1
    assert result["betting_status"] == "NO_BET"


def test_rejects_duplicate_predictions_and_non_utc_timestamp(tmp_path):
    odds = tmp_path / "odds.csv"
    predictions = tmp_path / "predictions.csv"
    _write(odds, ODDS_FIELDS, [_odds()])
    row = _prediction()
    _write(predictions, PREDICTION_FIELDS, [row, row])
    with pytest.raises(ValueError, match="duplicate"):
        compare_market_to_predictions(odds, predictions, tmp_path / "out.csv", tmp_path / "report.json")

    row["prediction_available_at_utc"] = "2026-11-20T17:00:00"
    _write(predictions, PREDICTION_FIELDS, [row])
    with pytest.raises(ValueError, match="explicitly use UTC"):
        compare_market_to_predictions(odds, predictions, tmp_path / "out.csv", tmp_path / "report.json")


def test_unsupported_lines_do_not_get_approximate_target_matches(tmp_path):
    odds = tmp_path / "odds.csv"
    predictions = tmp_path / "predictions.csv"
    _write(odds, ODDS_FIELDS, [_odds(line="4.5")])
    _write(predictions, PREDICTION_FIELDS, [_prediction(label="sog_3plus")])
    result = compare_market_to_predictions(odds, predictions, tmp_path / "out.csv", tmp_path / "report.json")
    assert result["matched_eligible_rows"] == 0
    assert result["unsupported_market_or_line_rows"] == 1


def test_empty_prediction_ledger_is_valid_no_bet(tmp_path):
    odds = tmp_path / "odds.csv"
    predictions = tmp_path / "predictions.csv"
    _write(odds, ODDS_FIELDS, [])
    _write(predictions, PREDICTION_FIELDS, [])
    result = compare_market_to_predictions(odds, predictions, tmp_path / "out.csv", tmp_path / "report.json")
    assert result["status"] == "NO_ELIGIBLE_COMPARISONS"
    assert result["betting_status"] == "NO_BET"


@pytest.mark.parametrize("tier,counter", [
    ("AGED", "aged_quote_rows_excluded"),
    ("STALE", "stale_quote_rows_excluded"),
    ("NOT_ASSESSED", "not_assessed_quote_rows_excluded"),
])
def test_nonfresh_quotes_are_excluded_from_market_comparisons(tmp_path, tier, counter):
    odds = tmp_path / "odds.csv"
    predictions = tmp_path / "predictions.csv"
    _write(odds, ODDS_FIELDS, [_odds() | {"freshness_tier": tier}])
    _write(predictions, PREDICTION_FIELDS, [_prediction()])

    result = compare_market_to_predictions(odds, predictions, tmp_path / "out.csv", tmp_path / "report.json")
    assert result["matched_eligible_rows"] == 0
    assert result[counter] == 1
    assert result["betting_status"] == "NO_BET"


def test_fresh_quote_without_complete_two_way_no_vig_pair_is_excluded(tmp_path):
    odds = tmp_path / "odds.csv"
    predictions = tmp_path / "predictions.csv"
    _write(odds, ODDS_FIELDS, [_odds(no_vig="")])
    _write(predictions, PREDICTION_FIELDS, [_prediction()])

    result = compare_market_to_predictions(odds, predictions, tmp_path / "out.csv", tmp_path / "report.json")
    assert result["matched_eligible_rows"] == 0
    assert result["missing_no_vig_market_rows_excluded"] == 1
    assert result["betting_status"] == "NO_BET"
