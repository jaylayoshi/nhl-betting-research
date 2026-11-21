"""Isolated recovery/replay test for the immutable JSON raw-snapshot archive."""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from .storage import connect, save_snapshot


def _canonical_payload(payload: Any) -> str:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    )


def _digest(payload: Any) -> str:
    return hashlib.sha256(_canonical_payload(payload).encode("utf-8")).hexdigest()


def replay_archive(archive_dir: str | Path, report_path: str | Path | None = None) -> dict[str, Any]:
    """Restore every archived snapshot into a disposable SQLite database and verify it."""
    root = Path(archive_dir)
    files = sorted(root.rglob("*.json")) if root.is_dir() else []
    errors: list[str] = []
    if not root.is_dir():
        errors.append(f"ARCHIVE_DIRECTORY_MISSING: {root}")
    elif not files:
        errors.append("NO_ARCHIVE_FILES_FOUND")

    restored = 0
    verified = 0
    if not errors:
        with tempfile.TemporaryDirectory(prefix="nhl-archive-replay-") as temporary:
            database = Path(temporary) / "recovery.sqlite3"
            connection = connect(database)
            try:
                for path in files:
                    relative = path.relative_to(root).as_posix()
                    try:
                        document = json.loads(path.read_text(encoding="utf-8"))
                        if not isinstance(document, dict):
                            raise ValueError("snapshot root must be a JSON object")
                        required = {
                            "snapshot_id", "source", "source_url", "retrieved_at",
                            "event_id", "payload_sha256", "validation_status", "payload",
                        }
                        missing = sorted(required - document.keys())
                        if missing:
                            raise ValueError(f"missing fields: {','.join(missing)}")
                        if document["validation_status"] != "VALID":
                            raise ValueError("validation_status is not VALID")
                        if not isinstance(document["snapshot_id"], int) or isinstance(document["snapshot_id"], bool) or document["snapshot_id"] < 1:
                            raise ValueError("snapshot_id must be a positive integer")
                        timestamp = document["retrieved_at"]
                        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                        if parsed.tzinfo is None or parsed.utcoffset() is None:
                            raise ValueError("retrieved_at must include a timezone")
                        if not isinstance(document["payload_sha256"], str) or _digest(document["payload"]) != document["payload_sha256"]:
                            raise ValueError("payload hash does not match archived payload")

                        replay_id = save_snapshot(
                            connection,
                            source=document["source"],
                            source_url=document["source_url"],
                            retrieved_at=timestamp,
                            event_id=document["event_id"],
                            payload=document["payload"],
                        )
                        restored += 1
                        row = connection.execute(
                            """SELECT source, source_url, retrieved_at, event_id,
                                      payload_sha256, payload_json, validation_status
                               FROM raw_snapshots WHERE snapshot_id = ?""",
                            (replay_id,),
                        ).fetchone()
                        expected = (
                            document["source"], document["source_url"], timestamp,
                            document["event_id"], document["payload_sha256"],
                            _canonical_payload(document["payload"]), "VALID",
                        )
                        actual = tuple(row) if row is not None else None
                        if actual != expected:
                            raise ValueError("restored SQLite record differs from archived snapshot")
                        verified += 1
                    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError, sqlite3.Error) as exc:
                        errors.append(f"REPLAY_FAILED: {relative}: {exc}")
            finally:
                connection.close()

    report = {
        "status": "FAILED" if errors or verified != len(files) else "PASSED",
        "archive_directory": str(root),
        "files_found": len(files),
        "snapshots_restored": restored,
        "snapshots_verified": verified,
        "error_count": len(errors),
        "errors": errors,
        "recovery_database": "TEMPORARY_ONLY",
        "permanent_database_modified": False,
        "archive_modified": False,
        "betting_status": "NO_BET",
    }
    if report_path is not None:
        target = Path(report_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay archived NHL snapshots into a disposable SQLite database.")
    parser.add_argument("--archive-dir", default="archive/raw")
    parser.add_argument("--report", default="data/processed/raw_archive_replay_report.json")
    args = parser.parse_args()
    report = replay_archive(args.archive_dir, args.report)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
