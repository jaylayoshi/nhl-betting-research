"""Independent integrity audit for the immutable JSON raw-snapshot archive."""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any


REQUIRED_FIELDS = {
    "snapshot_id", "source", "source_url", "retrieved_at", "event_id",
    "payload_sha256", "validation_status", "payload",
}


def _payload_digest(payload: Any) -> str:
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def audit_archive(archive_dir: str | Path, report_path: str | Path | None = None) -> dict[str, Any]:
    """Check every archived JSON snapshot without modifying archive files."""
    root = Path(archive_dir)
    errors: list[str] = []
    files = sorted(root.rglob("*.json")) if root.is_dir() else []
    if not root.is_dir():
        errors.append(f"ARCHIVE_DIRECTORY_MISSING: {root}")
    elif not files:
        errors.append("NO_ARCHIVE_FILES_FOUND")

    seen_snapshot_keys: set[tuple[str, int, str]] = set()
    checked = 0
    for path in files:
        relative = path.relative_to(root).as_posix()
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"INVALID_JSON: {relative}: {exc}")
            continue
        if not isinstance(document, dict):
            errors.append(f"ROOT_NOT_OBJECT: {relative}")
            continue
        missing = sorted(REQUIRED_FIELDS - document.keys())
        if missing:
            errors.append(f"MISSING_FIELDS: {relative}: {','.join(missing)}")
            continue

        checked += 1
        snapshot_id = document.get("snapshot_id")
        retrieved_at_value = document.get("retrieved_at")
        source_value = document.get("source")
        if not isinstance(snapshot_id, int) or isinstance(snapshot_id, bool) or snapshot_id < 1:
            errors.append(f"INVALID_SNAPSHOT_ID: {relative}")
        elif isinstance(source_value, str) and isinstance(retrieved_at_value, str):
            # Snapshot IDs are database-local and legitimately restart in each
            # workflow capture. Detect exact repeated capture identities instead.
            snapshot_key = (source_value, snapshot_id, retrieved_at_value)
            if snapshot_key in seen_snapshot_keys:
                errors.append(f"DUPLICATE_SNAPSHOT_CAPTURE: {relative}: {snapshot_key}")
            else:
                seen_snapshot_keys.add(snapshot_key)

        if document.get("validation_status") != "VALID":
            errors.append(f"INVALID_VALIDATION_STATUS: {relative}")
        source = document.get("source")
        source_url = document.get("source_url")
        if not isinstance(source, str) or not source.strip():
            errors.append(f"INVALID_SOURCE: {relative}")
        if not isinstance(source_url, str) or not source_url.startswith("https://"):
            errors.append(f"INVALID_SOURCE_URL: {relative}")

        retrieved_at = document.get("retrieved_at")
        try:
            parsed = datetime.fromisoformat(retrieved_at.replace("Z", "+00:00"))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("timezone missing")
            expected_parts = (parsed.strftime("%Y"), parsed.strftime("%m"), parsed.strftime("%d"))
            if tuple(path.relative_to(root).parts[:3]) != expected_parts:
                errors.append(f"DATE_DIRECTORY_MISMATCH: {relative}")
        except (AttributeError, TypeError, ValueError):
            errors.append(f"INVALID_RETRIEVED_AT: {relative}")

        digest = document.get("payload_sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            errors.append(f"INVALID_PAYLOAD_HASH_FORMAT: {relative}")
        else:
            try:
                actual = _payload_digest(document["payload"])
            except (TypeError, ValueError):
                errors.append(f"INVALID_PAYLOAD_JSON: {relative}")
            else:
                if actual != digest:
                    errors.append(f"PAYLOAD_HASH_MISMATCH: {relative}")

    report = {
        "status": "FAILED" if errors else "PASSED",
        "archive_directory": str(root),
        "files_found": len(files),
        "files_checked": checked,
        "unique_snapshot_capture_keys": len(seen_snapshot_keys),
        "error_count": len(errors),
        "errors": errors,
        "archive_modified": False,
        "betting_status": "NO_BET",
    }
    if report_path is not None:
        target = Path(report_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Independently audit immutable raw snapshot archive files.")
    parser.add_argument("--archive-dir", default="archive/raw")
    parser.add_argument("--report", default="data/processed/raw_archive_integrity_report.json")
    args = parser.parse_args()
    report = audit_archive(args.archive_dir, args.report)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
