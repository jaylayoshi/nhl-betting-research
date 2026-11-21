import hashlib
import json

from nhl_research.raw_archive_integrity import audit_archive


def write_snapshot(root, *, snapshot_id=1, payload=None, retrieved_at="2026-11-21T12:00:00+00:00", digest=None):
    payload = {"games": []} if payload is None else payload
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    digest = digest or hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    path = root / "2026" / "11" / "21" / f"{retrieved_at.replace(':', '-')}-nhl_api-{snapshot_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "snapshot_id": snapshot_id,
        "source": "nhl_api",
        "source_url": "https://api-web.nhle.com/v1/score/now",
        "retrieved_at": retrieved_at,
        "event_id": None,
        "payload_sha256": digest,
        "validation_status": "VALID",
        "payload": payload,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def test_archive_integrity_accepts_valid_snapshot_and_writes_report(tmp_path):
    archive = tmp_path / "archive" / "raw"
    write_snapshot(archive)
    report_path = tmp_path / "report.json"

    report = audit_archive(archive, report_path)

    assert report["status"] == "PASSED"
    assert report["files_found"] == 1
    assert report["files_checked"] == 1
    assert report["error_count"] == 0
    assert report["archive_modified"] is False
    assert json.loads(report_path.read_text(encoding="utf-8"))["betting_status"] == "NO_BET"


def test_archive_integrity_detects_payload_tampering(tmp_path):
    archive = tmp_path / "archive"
    path = write_snapshot(archive)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["payload"] = {"games": [{"gameId": 99}]}
    path.write_text(json.dumps(document), encoding="utf-8")

    report = audit_archive(archive)

    assert report["status"] == "FAILED"
    assert any("PAYLOAD_HASH_MISMATCH" in error for error in report["errors"])
    assert report["archive_modified"] is False


def test_archive_integrity_allows_database_local_ids_to_restart(tmp_path):
    archive = tmp_path / "archive"
    write_snapshot(archive, snapshot_id=1, retrieved_at="2026-11-21T12:00:00+00:00")
    write_snapshot(archive, snapshot_id=1, retrieved_at="2026-11-21T13:00:00+00:00")

    report = audit_archive(archive)

    assert report["status"] == "PASSED"
    assert report["files_checked"] == 2


def test_archive_integrity_detects_exact_duplicate_capture_identity(tmp_path):
    archive = tmp_path / "archive"
    original = write_snapshot(archive, snapshot_id=7)
    duplicate = archive / "2026" / "11" / "21" / "duplicate-copy.json"
    duplicate.write_text(original.read_text(encoding="utf-8"), encoding="utf-8")

    report = audit_archive(archive)

    assert report["status"] == "FAILED"
    assert any("DUPLICATE_SNAPSHOT_CAPTURE" in error for error in report["errors"])


def test_archive_integrity_detects_date_directory_mismatch(tmp_path):
    archive = tmp_path / "archive"
    write_snapshot(archive, retrieved_at="2026-11-22T12:00:00+00:00")

    report = audit_archive(archive)

    assert report["status"] == "FAILED"
    assert any("DATE_DIRECTORY_MISMATCH" in error for error in report["errors"])


def test_archive_integrity_fails_when_archive_is_empty(tmp_path):
    archive = tmp_path / "empty"
    archive.mkdir()
    report = audit_archive(archive)

    assert report["status"] == "FAILED"
    assert "NO_ARCHIVE_FILES_FOUND" in report["errors"]


def test_archive_integrity_detects_invalid_json(tmp_path):
    archive = tmp_path / "archive" / "2026" / "11" / "21"
    archive.mkdir(parents=True)
    (archive / "broken.json").write_text("{not-json", encoding="utf-8")

    report = audit_archive(tmp_path / "archive")

    assert report["status"] == "FAILED"
    assert any("INVALID_JSON" in error for error in report["errors"])
