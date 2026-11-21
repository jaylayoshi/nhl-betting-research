"""Reconcile current SQLite captures against the cumulative immutable archive."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=False, allow_nan=False)


def _digest(payload: Any) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _identity(source: Any, source_url: Any, retrieved_at: Any, event_id: Any,
              payload_sha256: Any, payload: Any, validation_status: Any) -> tuple:
    return (source, source_url, retrieved_at, event_id, payload_sha256,
            _canonical(payload), validation_status)


def reconcile_database_archive(database_path: str | Path, archive_dir: str | Path,
                               report_path: str | Path | None = None) -> dict[str, Any]:
    """Require every current DB capture to occur exactly once in the cumulative archive.

    The daily workflow creates a fresh capture database, while archive/raw is
    cumulative across workflow runs. Therefore archive-only records are expected
    historical records, not orphans; only current-DB-to-archive omissions fail.
    """
    database = Path(database_path)
    root = Path(archive_dir)
    errors: list[str] = []
    db_counts: Counter = Counter()
    archive_counts: Counter = Counter()
    database_rows = 0
    archive_files = sorted(root.rglob("*.json")) if root.is_dir() else []

    if not database.is_file():
        errors.append(f"DATABASE_MISSING: {database}")
    else:
        try:
            connection = sqlite3.connect(database)
            try:
                rows = connection.execute(
                    """SELECT source, source_url, retrieved_at, event_id,
                              payload_sha256, payload_json, validation_status
                       FROM raw_snapshots ORDER BY snapshot_id"""
                ).fetchall()
                database_rows = len(rows)
                for row_number, row in enumerate(rows, start=1):
                    try:
                        source, url, retrieved, event_id, digest, payload_json, status = row
                        payload = json.loads(payload_json)
                        if _digest(payload) != digest:
                            raise ValueError("database payload hash mismatch")
                        db_counts[_identity(source, url, retrieved, event_id,
                                             digest, payload, status)] += 1
                    except (TypeError, ValueError, json.JSONDecodeError) as exc:
                        errors.append(f"DATABASE_RECORD_INVALID: row {row_number}: {exc}")
            finally:
                connection.close()
        except sqlite3.Error as exc:
            errors.append(f"DATABASE_READ_FAILED: {exc}")

    if not root.is_dir():
        errors.append(f"ARCHIVE_DIRECTORY_MISSING: {root}")
    elif not archive_files:
        errors.append("NO_ARCHIVE_FILES_FOUND")

    archive_parse_errors = 0
    for path in archive_files:
        relative = path.relative_to(root).as_posix()
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise ValueError("root must be a JSON object")
            required = {"source", "source_url", "retrieved_at", "event_id",
                        "payload_sha256", "validation_status", "payload"}
            missing = sorted(required - document.keys())
            if missing:
                raise ValueError(f"missing fields: {','.join(missing)}")
            payload = document["payload"]
            if _digest(payload) != document["payload_sha256"]:
                raise ValueError("payload hash mismatch")
            archive_counts[_identity(
                document["source"], document["source_url"], document["retrieved_at"],
                document["event_id"], document["payload_sha256"], payload,
                document["validation_status"],
            )] += 1
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            archive_parse_errors += 1
            errors.append(f"ARCHIVE_RECORD_INVALID: {relative}: {exc}")

    matched = 0
    missing = 0
    duplicate_archive_matches = 0
    for identity, count in db_counts.items():
        available = archive_counts[identity]
        matched += min(count, available)
        if available < count:
            missing += count - available
        if available > 1 and count > 0:
            duplicate_archive_matches += available - 1

    archive_records = sum(archive_counts.values())
    database_unique = len(db_counts)
    archive_unique = len(archive_counts)
    archive_only = max(0, archive_records - matched)
    if database_rows == 0:
        errors.append("NO_DATABASE_SNAPSHOTS_FOUND")
    if missing:
        errors.append(f"DATABASE_SNAPSHOTS_MISSING_FROM_ARCHIVE: {missing}")

    report = {
        "status": "FAILED" if errors else "PASSED",
        "database_path": str(database),
        "archive_directory": str(root),
        "database_snapshot_rows": database_rows,
        "database_unique_capture_records": database_unique,
        "archive_files_found": len(archive_files),
        "archive_records_parsed": archive_records,
        "archive_unique_capture_records": archive_unique,
        "database_records_matched_exactly_once_or_more": matched,
        "database_records_missing_from_archive": missing,
        "archive_records_not_in_current_database": archive_only,
        "archive_duplicate_matches_for_current_database": duplicate_archive_matches,
        "archive_parse_errors": archive_parse_errors,
        "error_count": len(errors),
        "errors": errors,
        "comparison_scope": "CURRENT_RUN_DATABASE_TO_CUMULATIVE_ARCHIVE",
        "archive_only_records_are_expected_historical_captures": True,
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
    parser = argparse.ArgumentParser(
        description="Reconcile current SQLite snapshots against the cumulative raw archive."
    )
    parser.add_argument("--database", default="data/database/nhl_research.sqlite3")
    parser.add_argument("--archive-dir", default="archive/raw")
    parser.add_argument("--report", default="data/processed/raw_archive_reconciliation_report.json")
    args = parser.parse_args()
    report = reconcile_database_archive(args.database, args.archive_dir, args.report)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
