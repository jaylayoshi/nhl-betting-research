import csv
import hashlib
import json

import pytest

from nhl_research.prop_line_market_archive import archive_snapshot, audit_archive


FIELDS = [
    "observed_at_utc", "event_start_utc", "sportsbook", "game_id", "game_date",
    "player_id", "player_name", "market_type", "line", "side", "american_odds",
    "source_url", "source_record_id", "captured_at_utc", "provider_event_id",
    "provider_market_key", "provider_outcome_id", "book_outcome_id",
]


def _inputs(tmp_path, *, captured="2026-11-22T00:06:21.198594Z"):
    csv_path = tmp_path / "observations.csv"
    row = {
        "observed_at_utc": "2026-11-21T15:45:24.284082Z",
        "event_start_utc": "2026-11-22T00:00:00Z",
        "sportsbook": "betmgm", "game_id": "2026020364", "game_date": "2026-11-21",
        "player_id": "8484166", "player_name": "Example Player",
        "market_type": "player_sog", "line": "2.5", "side": "OVER",
        "american_odds": "-120", "source_url": "https://api.prop-line.com/v1/sports/hockey_nhl/odds",
        "source_record_id": "prop-line:abc123", "captured_at_utc": captured,
        "provider_event_id": "760396", "provider_market_key": "player_shots_on_goal",
        "provider_outcome_id": "outcome-1", "book_outcome_id": "book-outcome-1",
    }
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow(row)
    report = {
        "status": "QUOTES_COLLECTED", "betting_status": "NO_BET",
        "captured_at_utc": captured, "eligible_book_quote_rows": 1,
        "events_received": 1, "events_reconciled": 1,
        "conventional_books_seen": ["betmgm"],
    }
    report_path = tmp_path / "collector.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    return csv_path, report_path


def test_archive_snapshot_writes_immutable_csv_and_manifest(tmp_path):
    csv_path, report_path = _inputs(tmp_path)
    root = tmp_path / "archive"
    result = archive_snapshot(csv_path, report_path, root)

    assert result["status"] == "ARCHIVED"
    assert result["observation_rows"] == 1
    assert result["betting_status"] == "NO_BET"
    assert result["archive_modified"] is True
    report = audit_archive(root)
    assert report["status"] == "PASSED"
    assert report["manifests_checked"] == 1


def test_archive_snapshot_is_idempotent_for_exact_replay(tmp_path):
    csv_path, report_path = _inputs(tmp_path)
    root = tmp_path / "archive"
    archive_snapshot(csv_path, report_path, root)

    result = archive_snapshot(csv_path, report_path, root)

    assert result["status"] == "ALREADY_ARCHIVED"
    assert result["archive_modified"] is False


def test_archive_snapshot_refuses_conflicting_existing_capture(tmp_path):
    csv_path, report_path = _inputs(tmp_path)
    root = tmp_path / "archive"
    archive_snapshot(csv_path, report_path, root)
    csv_path.write_text("different\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        archive_snapshot(csv_path, report_path, root)


def test_archive_snapshot_requires_no_bet_and_valid_collector_status(tmp_path):
    csv_path, report_path = _inputs(tmp_path)
    report = json.loads(report_path.read_text())
    report["betting_status"] = "BET"
    report_path.write_text(json.dumps(report))

    with pytest.raises(ValueError, match="NO_BET"):
        archive_snapshot(csv_path, report_path, tmp_path / "archive")


def test_archive_snapshot_rejects_row_count_mismatch(tmp_path):
    csv_path, report_path = _inputs(tmp_path)
    report = json.loads(report_path.read_text())
    report["eligible_book_quote_rows"] = 2
    report_path.write_text(json.dumps(report))

    with pytest.raises(ValueError, match="row count"):
        archive_snapshot(csv_path, report_path, tmp_path / "archive")


def test_archive_integrity_detects_csv_tampering(tmp_path):
    csv_path, report_path = _inputs(tmp_path)
    root = tmp_path / "archive"
    archive_snapshot(csv_path, report_path, root)
    archived_csv = next(root.rglob("*.csv"))
    archived_csv.write_text(archived_csv.read_text() + "#tampered\n")

    report = audit_archive(root)

    assert report["status"] == "FAILED"
    assert any("OBSERVATIONS_HASH_MISMATCH" in error for error in report["errors"])
    assert report["archive_modified"] is False


def test_archive_integrity_fails_when_manifest_missing_csv(tmp_path):
    csv_path, report_path = _inputs(tmp_path)
    root = tmp_path / "archive"
    archive_snapshot(csv_path, report_path, root)
    next(root.rglob("*.csv")).unlink()

    report = audit_archive(root)

    assert report["status"] == "FAILED"
    assert any("OBSERVATIONS_FILE_MISSING" in error for error in report["errors"])


def test_archive_snapshot_rejects_naive_capture_timestamp(tmp_path):
    csv_path, report_path = _inputs(tmp_path, captured="2026-11-22T00:06:21")
    with pytest.raises(ValueError, match="UTC"):
        archive_snapshot(csv_path, report_path, tmp_path / "archive")

def test_archive_snapshot_preserves_empty_capture_as_valid_evidence(tmp_path):
    csv_path, report_path = _inputs(tmp_path)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
    report = json.loads(report_path.read_text())
    report["status"] = "NO_ELIGIBLE_QUOTES"
    report["eligible_book_quote_rows"] = 0
    report_path.write_text(json.dumps(report), encoding="utf-8")

    result = archive_snapshot(csv_path, report_path, tmp_path / "archive")

    assert result["status"] == "ARCHIVED"
    assert result["observation_rows"] == 0
    assert result["collector_status"] == "NO_ELIGIBLE_QUOTES"
    assert audit_archive(tmp_path / "archive")["status"] == "PASSED"
