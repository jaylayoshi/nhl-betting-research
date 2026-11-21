import csv
from datetime import datetime, timezone

import pytest

from nhl_research.player_evidence_freshness import audit_player_evidence_freshness


FIELDS = [
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "participation_status", "source_evidence_type",
    "source_review_status", "reviewed_at_utc", "source_url", "source_record_id",
]


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _row(observed="2026-11-21T17:00:00Z", event="2026-11-21T23:00:00Z",
         status="CONFIRMED", reviewed="2026-11-21T17:05:00Z"):
    return {
        "observed_at_utc": observed, "event_start_utc": event,
        "game_id": "2026020301", "game_date": "2026-11-21",
        "team_abbrev": "VAN", "opponent_abbrev": "EDM",
        "player_id": "8478402", "player_name": "Example Player",
        "position_group": "skaters", "participation_status": status,
        "source_evidence_type": "OFFICIAL_GAME_ROSTER",
        "source_review_status": "VERIFIED", "reviewed_at_utc": reviewed,
        "source_url": "https://www.nhl.com/example", "source_record_id": "record-1",
    }


def _run(tmp_path, rows, now=datetime(2026, 11, 21, 18, tzinfo=timezone.utc), stale=60, window=6):
    source = tmp_path / "approved.csv"
    _write(source, rows)
    return audit_player_evidence_freshness(
        source, tmp_path / "freshness.csv", tmp_path / "report.json",
        now_utc=now, stale_after_minutes=stale, priority_window_hours=window,
    )


def test_fresh_evidence_is_current_and_status_preserved(tmp_path):
    report = _run(tmp_path, [_row(observed="2026-11-21T17:30:00Z")])
    assert report["freshness_status_counts"]["FRESH"] == 1
    with (tmp_path / "freshness.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["participation_status"] == "CONFIRMED"
    assert row["review_priority"] == "CURRENT"


def test_stale_confirmation_near_event_enters_review_now_queue(tmp_path):
    report = _run(tmp_path, [_row(observed="2026-11-21T16:30:00Z", reviewed="2026-11-21T16:35:00Z")], now=datetime(2026, 11, 21, 18, tzinfo=timezone.utc))
    assert report["stale_confirmed_rows"] == 1
    with (tmp_path / "freshness.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["freshness_status"] == "STALE"
    assert row["review_priority"] == "REVIEW_NOW"
    assert row["participation_status"] == "CONFIRMED"


def test_stale_evidence_far_from_event_is_review_before_game(tmp_path):
    report = _run(
        tmp_path, [_row(observed="2026-11-21T16:30:00Z", event="2026-11-22T12:00:00Z", reviewed="2026-11-21T16:35:00Z")],
        now=datetime(2026, 11, 21, 18, tzinfo=timezone.utc),
    )
    with (tmp_path / "freshness.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["review_priority"] == "REVIEW_BEFORE_GAME"


def test_started_event_is_closed_not_reclassified(tmp_path):
    _run(tmp_path, [_row()], now=datetime(2026, 11, 22, 0, tzinfo=timezone.utc))
    with (tmp_path / "freshness.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["freshness_status"] == "EVENT_STARTED"
    assert row["review_priority"] == "CLOSED"
    assert row["participation_status"] == "CONFIRMED"


def test_empty_input_is_valid(tmp_path):
    report = _run(tmp_path, [])
    assert report["audited_rows"] == 0
    assert report["status"] == "NO_PLAYER_EVIDENCE_TO_AUDIT"
    with (tmp_path / "freshness.csv").open(encoding="utf-8") as handle:
        assert len(handle.readlines()) == 1


def test_future_observation_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="future"):
        _run(tmp_path, [_row(observed="2026-11-21T19:00:00Z")])


def test_non_utc_timestamp_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="UTC"):
        _run(tmp_path, [_row(observed="2026-11-21T17:00:00-05:00")])


def test_evidence_after_event_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="precede"):
        _run(tmp_path, [_row(observed="2026-11-21T23:01:00Z")], now=datetime(2026, 11, 22, 0, tzinfo=timezone.utc))


def test_invalid_threshold_is_rejected(tmp_path):
    source = tmp_path / "approved.csv"
    _write(source, [])
    with pytest.raises(ValueError, match="stale_after_minutes"):
        audit_player_evidence_freshness(source, tmp_path / "out.csv", tmp_path / "report.json",
                                        stale_after_minutes=0)
