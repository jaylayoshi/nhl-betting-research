import hashlib
import json

from nhl_research.raw_archive_reconciliation import reconcile_database_archive
from nhl_research.storage import connect, save_snapshot


def _create_db(path):
    connection = connect(path)
    payload = {"score": [{"gameId": 2026020001, "home": 2}]}
    retrieved = "2026-11-21T12:00:00+00:00"
    save_snapshot(
        connection, source="nhl_api",
        source_url="https://api-web.nhle.com/v1/score/now",
        retrieved_at=retrieved, event_id="2026020001", payload=payload,
    )
    connection.close()
    return payload, retrieved


def _write_archive(root, payload, retrieved, *, event_id="2026020001"):
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    document = {
        "snapshot_id": 1,
        "source": "nhl_api",
        "source_url": "https://api-web.nhle.com/v1/score/now",
        "retrieved_at": retrieved,
        "event_id": event_id,
        "payload_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "validation_status": "VALID",
        "payload": payload,
    }
    safe = retrieved.replace(":", "-")
    suffix = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]
    path = root / "2026" / "11" / "21" / f"capture-{safe}-{suffix}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, sort_keys=True, indent=2), encoding="utf-8")
    return path


def test_current_database_capture_matches_archive_exactly(tmp_path):
    db = tmp_path / "capture.sqlite3"
    archive = tmp_path / "archive"
    payload, retrieved = _create_db(db)
    _write_archive(archive, payload, retrieved)

    report = reconcile_database_archive(db, archive)

    assert report["status"] == "PASSED"
    assert report["database_snapshot_rows"] == 1
    assert report["database_records_matched_exactly_once_or_more"] == 1
    assert report["database_records_missing_from_archive"] == 0
    assert report["archive_records_not_in_current_database"] == 0
    assert report["permanent_database_modified"] is False
    assert report["archive_modified"] is False


def test_historical_archive_only_records_are_expected_and_do_not_fail(tmp_path):
    db = tmp_path / "capture.sqlite3"
    archive = tmp_path / "archive"
    payload, retrieved = _create_db(db)
    _write_archive(archive, payload, retrieved)
    old_payload = {"older": True}
    _write_archive(archive, old_payload, "2026-11-20T12:00:00+00:00")

    report = reconcile_database_archive(db, archive)

    assert report["status"] == "PASSED"
    assert report["archive_records_not_in_current_database"] == 1
    assert report["archive_only_records_are_expected_historical_captures"] is True


def test_missing_database_capture_fails_reconciliation(tmp_path):
    db = tmp_path / "capture.sqlite3"
    archive = tmp_path / "archive"
    payload, retrieved = _create_db(db)
    _write_archive(archive, {"different": "payload"}, retrieved)

    report = reconcile_database_archive(db, archive)

    assert report["status"] == "FAILED"
    assert report["database_records_missing_from_archive"] == 1
    assert any("DATABASE_SNAPSHOTS_MISSING_FROM_ARCHIVE" in error for error in report["errors"])


def test_archive_payload_tampering_fails_reconciliation(tmp_path):
    db = tmp_path / "capture.sqlite3"
    archive = tmp_path / "archive"
    payload, retrieved = _create_db(db)
    path = _write_archive(archive, payload, retrieved)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["payload"]["score"][0]["home"] = 99
    path.write_text(json.dumps(document), encoding="utf-8")

    report = reconcile_database_archive(db, archive)

    assert report["status"] == "FAILED"
    assert report["archive_parse_errors"] == 1


def test_empty_database_fails_closed(tmp_path):
    db = tmp_path / "empty.sqlite3"
    connection = connect(db)
    connection.close()
    archive = tmp_path / "archive"
    archive.mkdir()

    report = reconcile_database_archive(db, archive)

    assert report["status"] == "FAILED"
    assert any("NO_DATABASE_SNAPSHOTS_FOUND" in error for error in report["errors"])
