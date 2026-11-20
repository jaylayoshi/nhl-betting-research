import csv
import json

import pytest

from nhl_research.market_odds import audit_market_odds, american_to_decimal, implied_probability


FIELDS = [
    "observed_at_utc", "event_start_utc", "sportsbook", "game_id", "game_date",
    "player_id", "player_name", "market_type", "line", "side", "american_odds",
    "source_url", "source_record_id",
]


def _write_rows(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _row(side, odds, record_id):
    return {
        "observed_at_utc": "2026-11-20T18:00:00Z",
        "event_start_utc": "2026-11-20T23:00:00Z",
        "sportsbook": "Bet365",
        "game_id": "2026020301",
        "game_date": "2026-11-20",
        "player_id": "8478402",
        "player_name": "Example Player",
        "market_type": "player_sog",
        "line": "2.5",
        "side": side,
        "american_odds": str(odds),
        "source_url": "https://example.com/market",
        "source_record_id": record_id,
    }


def test_converts_american_odds_and_calculates_two_way_no_vig_prices(tmp_path):
    assert american_to_decimal(-110) == pytest.approx(1.9090909)
    assert implied_probability(-110) == pytest.approx(0.5238095)
    source = tmp_path / "market_odds.csv"
    output = tmp_path / "audited.csv"
    report_path = tmp_path / "report.json"
    _write_rows(source, [_row("OVER", -110, "over-1"), _row("UNDER", -110, "under-1")])

    result = audit_market_odds(source, output, report_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    with output.open("r", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    assert result["input_rows"] == 2
    assert result["complete_two_way_market_pairs"] == 1
    assert result["betting_status"] == "NO_BET"
    assert report["status"] == "MARKET_DATA_AUDITED"
    assert float(rows[0]["no_vig_probability"]) == pytest.approx(0.5)
    assert float(rows[1]["no_vig_probability"]) == pytest.approx(0.5)
    assert float(rows[0]["market_overround"]) > 0


def test_one_sided_market_keeps_raw_probability_but_no_vig_is_blank(tmp_path):
    source = tmp_path / "market_odds.csv"
    output = tmp_path / "audited.csv"
    report_path = tmp_path / "report.json"
    _write_rows(source, [_row("OVER", +120, "over-1")])

    result = audit_market_odds(source, output, report_path)
    with output.open("r", newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))

    assert result["incomplete_two_way_market_groups"] == 1
    assert row["implied_probability"] == "0.45454545454545453"
    assert row["no_vig_probability"] == ""
    assert row["market_overround"] == ""


def test_rejects_duplicate_market_side_and_non_utc_timestamp(tmp_path):
    source = tmp_path / "market_odds.csv"
    row = _row("OVER", -110, "over-1")
    _write_rows(source, [row, row])
    with pytest.raises(ValueError, match="duplicate"):
        audit_market_odds(source, tmp_path / "out.csv", tmp_path / "report.json")

    row["observed_at_utc"] = "2026-11-20T10:00:00"
    _write_rows(source, [row])
    with pytest.raises(ValueError, match="explicitly use UTC"):
        audit_market_odds(source, tmp_path / "out.csv", tmp_path / "report.json")


def test_rejects_observation_at_or_after_event_start(tmp_path):
    source = tmp_path / "market_odds.csv"
    row = _row("OVER", -110, "over-1")
    row["observed_at_utc"] = row["event_start_utc"]
    _write_rows(source, [row])
    with pytest.raises(ValueError, match="must precede event start"):
        audit_market_odds(source, tmp_path / "out.csv", tmp_path / "report.json")
