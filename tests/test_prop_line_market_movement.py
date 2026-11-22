import csv
import json

import pytest

from nhl_research.prop_line_market_archive import archive_snapshot
from nhl_research.prop_line_market_movement import analyze_market_movement


FIELDS = [
    "observed_at_utc", "event_start_utc", "sportsbook", "game_id", "game_date",
    "player_id", "player_name", "market_type", "line", "side", "american_odds",
    "source_url", "source_record_id", "captured_at_utc", "provider_event_id",
    "provider_market_key", "provider_outcome_id", "book_outcome_id",
]


def _archive_capture(root, tmp_path, captured, odds, *, line="2.5", side="OVER", suffix="a"):
    observed = captured.replace(":00Z", ":00Z")
    row = {
        "observed_at_utc": observed,
        "event_start_utc": "2026-11-24T03:00:00Z",
        "sportsbook": "betmgm", "game_id": "2026020364", "game_date": "2026-11-23",
        "player_id": "8484166", "player_name": "Example Player",
        "market_type": "player_sog", "line": line, "side": side,
        "american_odds": str(odds),
        "source_url": "https://api.prop-line.com/v1/sports/hockey_nhl/odds",
        "source_record_id": f"prop-line:{suffix}", "captured_at_utc": captured,
        "provider_event_id": "760396", "provider_market_key": "player_shots_on_goal",
        "provider_outcome_id": f"outcome-{suffix}", "book_outcome_id": f"book-{suffix}",
    }
    csv_path = tmp_path / f"{suffix}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow(row)
    report_path = tmp_path / f"{suffix}.json"
    report_path.write_text(json.dumps({
        "status": "QUOTES_COLLECTED", "betting_status": "NO_BET",
        "captured_at_utc": captured, "eligible_book_quote_rows": 1,
        "events_received": 1, "events_reconciled": 1,
        "conventional_books_seen": ["betmgm"],
    }), encoding="utf-8")
    archive_snapshot(csv_path, report_path, root)


def test_market_movement_compares_only_exact_quote_identity(tmp_path):
    root = tmp_path / "archive"
    _archive_capture(root, tmp_path, "2026-11-22T10:00:00Z", -120, suffix="one")
    _archive_capture(root, tmp_path, "2026-11-22T11:00:00Z", -135, suffix="two")
    # A different line is a different identity and must not be merged.
    _archive_capture(root, tmp_path, "2026-11-22T12:00:00Z", -150, line="3.5", suffix="three")

    output = tmp_path / "movement.csv"
    report_path = tmp_path / "movement.json"
    report = analyze_market_movement(root, output, report_path)

    assert report["status"] == "ANALYZED"
    assert report["archived_quote_rows"] == 3
    assert report["exact_quote_identities"] == 2
    assert report["identities_with_multiple_captures"] == 1
    assert report["identities_with_first_to_last_price_change"] == 1
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1
    assert rows[0]["line"] == "2.5"
    assert rows[0]["first_american_odds"] == "-120"
    assert rows[0]["last_american_odds"] == "-135"
    assert rows[0]["price_changed"] == "true"
    assert report["betting_status"] == "NO_BET"


def test_market_movement_keeps_side_and_sportsbook_separate(tmp_path):
    root = tmp_path / "archive"
    _archive_capture(root, tmp_path, "2026-11-22T10:00:00Z", -120, suffix="one")
    _archive_capture(root, tmp_path, "2026-11-22T11:00:00Z", -130, suffix="two")
    _archive_capture(root, tmp_path, "2026-11-22T12:00:00Z", 105, side="UNDER", suffix="three")

    report = analyze_market_movement(root, tmp_path / "movement.csv", tmp_path / "report.json")

    assert report["exact_quote_identities"] == 2
    assert report["identities_with_multiple_captures"] == 1


def test_market_movement_aborts_on_archive_integrity_failure(tmp_path):
    root = tmp_path / "archive"
    _archive_capture(root, tmp_path, "2026-11-22T10:00:00Z", -120, suffix="one")
    archived_csv = next(root.rglob("*.csv"))
    archived_csv.write_text(archived_csv.read_text() + "#tampered\n", encoding="utf-8")

    with pytest.raises(ValueError, match="integrity audit failed"):
        analyze_market_movement(root, tmp_path / "movement.csv", tmp_path / "report.json")
