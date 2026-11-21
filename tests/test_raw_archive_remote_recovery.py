from __future__ import annotations

import json
from pathlib import Path
import subprocess

from nhl_research.raw_archive_remote_recovery import verify_remote_archive_recovery


def _git(path: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)


def _snapshot(snapshot_id: int) -> dict:
    import hashlib

    payload = {"game": snapshot_id, "values": [1, 2, 3]}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {
        "snapshot_id": snapshot_id,
        "source": "nhl_api",
        "source_url": "https://api-web.nhle.com/v1/schedule/now",
        "retrieved_at": f"2026-11-21T12:00:0{snapshot_id}+00:00",
        "event_id": str(snapshot_id),
        "payload_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
        "validation_status": "VALID",
        "payload": payload,
    }


def _repository(tmp_path: Path, documents: list[dict]) -> Path:
    repo = tmp_path / "repo"
    archive = repo / "archive" / "raw"
    archive.mkdir(parents=True)
    for document in documents:
        (archive / f"{document['snapshot_id']}.json").write_text(
            json.dumps(document), encoding="utf-8"
        )
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "add", "archive/raw")
    _git(repo, "commit", "-m", "archive snapshots")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


def test_recovers_and_replays_committed_remote_archive(tmp_path: Path) -> None:
    repo = _repository(tmp_path, [_snapshot(1), _snapshot(2)])

    report = verify_remote_archive_recovery(repository=repo)

    assert report["status"] == "PASSED"
    assert report["committed_archive_files_extracted"] == 2
    assert report["snapshots_restored"] == 2
    assert report["snapshots_verified"] == 2
    assert report["recovery_source"] == "COMMITTED_GIT_TREE"
    assert report["recovery_storage"] == "TEMPORARY_ONLY"
    assert report["repository_modified"] is False
    assert report["permanent_database_modified"] is False


def test_recovery_uses_committed_bytes_not_uncommitted_worktree_changes(tmp_path: Path) -> None:
    repo = _repository(tmp_path, [_snapshot(1)])
    working_file = repo / "archive" / "raw" / "1.json"
    working_file.write_text("{tampered working copy", encoding="utf-8")

    report = verify_remote_archive_recovery(repository=repo)

    assert report["status"] == "PASSED"
    assert report["snapshots_verified"] == 1


def test_missing_remote_ref_fails_closed(tmp_path: Path) -> None:
    repo = _repository(tmp_path, [_snapshot(1)])

    report = verify_remote_archive_recovery(
        repository=repo, remote_ref="origin/missing"
    )

    assert report["status"] == "FAILED"
    assert report["error_count"] > 0
    assert report["snapshots_verified"] == 0


def test_empty_committed_archive_fails_closed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "archive" / "raw").mkdir(parents=True)
    (repo / "archive" / "raw" / ".keep").write_text("tracked archive directory", encoding="utf-8")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "add", "archive/raw")
    _git(repo, "commit", "-m", "tracked empty archive")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    report = verify_remote_archive_recovery(repository=repo)

    assert report["status"] == "FAILED"
    assert "NO_COMMITTED_ARCHIVE_JSON_FILES_FOUND" in report["errors"]


def test_invalid_committed_json_fails_replay(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    archive = repo / "archive" / "raw"
    archive.mkdir(parents=True)
    (archive / "bad.json").write_text("{not json", encoding="utf-8")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "add", "archive/raw")
    _git(repo, "commit", "-m", "bad archive")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    report = verify_remote_archive_recovery(repository=repo)

    assert report["status"] == "FAILED"
    assert report["committed_archive_files_extracted"] == 1
    assert report["snapshots_verified"] == 0


def test_report_is_written_with_no_mutation_flags(tmp_path: Path) -> None:
    repo = _repository(tmp_path, [_snapshot(1)])
    output = tmp_path / "report.json"

    report = verify_remote_archive_recovery(repository=repo, report_path=output)

    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved == report
    assert saved["repository_modified"] is False
    assert saved["archive_modified"] is False
