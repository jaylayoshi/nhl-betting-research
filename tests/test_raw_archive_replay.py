import hashlib
import json

from nhl_research.raw_archive_replay import replay_archive


def write_snapshot(root, *, snapshot_id=1, payload=None, retrieved_at="2026-11-21T12:00:00+00:00"):
    payload = {"games": [{"gameId": 2026020001}]} if payload is None else payload
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    path = root / "2026" / "11" / "21" / f"snapshot-{snapshot_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "snapshot_id": snapshot_id,
        "source": "nhl_api",
        "source_url": "https://api-web.nhle.com/v1/score/now",
        "retrieved_at": retrieved_at,
        "event_id": "2026020001",
        "payload_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "validation_status": "VALID",
        "payload": payload,
    }, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return path


def test_replay_restores_and_verifies_snapshot_in_temporary_database(tmp_path):
    archive = tmp_path / "archive"
    path = write_snapshot(archive)
    original = path.read_bytes()
    report_path = tmp_path / "report.json"

    report = replay_archive(archive, report_path)

    assert report["status"] == "PASSED"
    assert report["files_found"] == 1
    assert report["snapshots_restored"] == 1
    assert report["snapshots_verified"] == 1
    assert report["error_count"] == 0
    assert report["recovery_database"] == "TEMPORARY_ONLY"
    assert report["permanent_database_modified"] is False
    assert report["archive_modified"] is False
    assert path.read_bytes() == original
    assert json.loads(report_path.read_text(encoding="utf-8"))["betting_status"] == "NO_BET"


def test_replay_detects_payload_hash_mismatch(tmp_path):
    archive = tmp_path / "archive"
    path = write_snapshot(archive)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["payload"] = {"games": [{"gameId": 99}]}
    path.write_text(json.dumps(document), encoding="utf-8")

    report = replay_archive(archive)

    assert report["status"] == "FAILED"
    assert report["snapshots_verified"] == 0
    assert any("payload hash does not match" in error for error in report["errors"])


def test_replay_rejects_timezone_naive_timestamp(tmp_path):
    archive = tmp_path / "archive"
    write_snapshot(archive, retrieved_at="2026-11-21T12:00:00")

    report = replay_archive(archive)

    assert report["status"] == "FAILED"
    assert any("timezone" in error for error in report["errors"])


def test_replay_fails_for_empty_archive(tmp_path):
    archive = tmp_path / "empty"
    archive.mkdir()

    report = replay_archive(archive)

    assert report["status"] == "FAILED"
    assert "NO_ARCHIVE_FILES_FOUND" in report["errors"]


def test_replay_reports_invalid_json(tmp_path):
    archive = tmp_path / "archive" / "2026" / "11" / "21"
    archive.mkdir(parents=True)
    (archive / "broken.json").write_text("{broken", encoding="utf-8")

    report = replay_archive(tmp_path / "archive")

    assert report["status"] == "FAILED"
    assert any("REPLAY_FAILED" in error for error in report["errors"])
