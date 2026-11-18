from datetime import timezone

import pytest

from nhl_research.status import PipelineStatus, default_status
from nhl_research.storage import connect, save_snapshot
from nhl_research.validation import (
    ValidationError, parse_utc_timestamp, payload_sha256,
)


def test_safe_default_is_no_bet():
    assert default_status() == PipelineStatus.NO_BET


def test_timestamp_requires_timezone():
    with pytest.raises(ValidationError):
        parse_utc_timestamp("2026-11-18T12:00:00")


def test_timestamp_normalizes_to_utc():
    result = parse_utc_timestamp("2026-11-18T12:00:00+00:00")
    assert result.tzinfo == timezone.utc


def test_payload_hash_is_deterministic():
    assert payload_sha256({"b": 2, "a": 1}) == payload_sha256({"a": 1, "b": 2})


def test_snapshot_is_append_only(tmp_path):
    db = connect(tmp_path / "test.sqlite")
    first = save_snapshot(
        db, source="test", source_url="https://example.com/feed",
        retrieved_at="2026-11-18T12:00:00Z", event_id="TEST-1",
        payload={"score": 0})
    second = save_snapshot(
        db, source="test", source_url="https://example.com/feed",
        retrieved_at="2026-11-18T12:01:00Z", event_id="TEST-1",
        payload={"score": 1})
    rows = db.execute("SELECT * FROM raw_snapshots ORDER BY snapshot_id").fetchall()
    db.close()
    assert second > first
    assert len(rows) == 2
    assert rows[0]["payload_json"] != rows[1]["payload_json"]


def test_invalid_source_url_is_rejected(tmp_path):
    db = connect(tmp_path / "test.sqlite")
    with pytest.raises(ValidationError):
        save_snapshot(
            db, source="test", source_url="file:///tmp/payload",
            retrieved_at="2026-11-18T12:00:00Z", payload={})
    db.close()
