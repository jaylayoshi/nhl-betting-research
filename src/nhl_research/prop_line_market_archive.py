"""Append-only private archive for timestamped PropLine market snapshots.

Raw quote rows are retained only in the private repository for internal research.
Existing snapshot files are never overwritten; exact replays are idempotent.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

REQUIRED_CSV_FIELDS = {
    "observed_at_utc", "event_start_utc", "sportsbook", "game_id",
    "player_id", "market_type", "line", "side", "american_odds",
    "source_record_id", "captured_at_utc",
}


def _utc(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is missing.")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} is not ISO-8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly be UTC.")
    return parsed.astimezone(timezone.utc)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def archive_snapshot(
    observations_csv: str | Path,
    collector_report_json: str | Path,
    archive_dir: str | Path = "archive/market/prop_line",
) -> dict[str, Any]:
    """Store one collector CSV and a hash manifest without replacing prior data."""
    csv_path = Path(observations_csv)
    report_path = Path(collector_report_json)
    if not csv_path.is_file() or not report_path.is_file():
        raise FileNotFoundError("Both observations CSV and collector report are required.")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or report.get("status") not in {"QUOTES_COLLECTED", "NO_ELIGIBLE_QUOTES"}:
        raise ValueError("Collector report must represent a completed quote capture.")
    if report.get("betting_status") != "NO_BET":
        raise ValueError("Collector report must preserve betting_status=NO_BET.")
    captured = _utc(report.get("captured_at_utc"), "captured_at_utc")
    captured_text = captured.isoformat().replace("+00:00", "Z")
    csv_bytes = csv_path.read_bytes()
    digest = _sha256(csv_bytes)
    day_dir = Path(archive_dir) / captured.strftime("%Y") / captured.strftime("%m") / captured.strftime("%d")
    stamp = re.sub(r"[^0-9A-Za-zT_-]", "-", captured_text)
    stem = stamp
    csv_target = day_dir / f"{stem}.csv"
    manifest_target = day_dir / f"{stem}.json"
    if csv_target.exists() and csv_target.read_bytes() != csv_bytes:
        raise FileExistsError("Conflicting existing PropLine archive snapshot; refusing overwrite.")
    with csv_path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        missing = sorted(REQUIRED_CSV_FIELDS - fields)
        if missing:
            raise ValueError(f"Observations CSV is missing fields: {','.join(missing)}")
        rows = list(reader)
    if len(rows) != report.get("eligible_book_quote_rows"):
        raise ValueError("CSV row count does not match collector report.")
    if any(row.get("captured_at_utc") != captured_text for row in rows):
        raise ValueError("CSV capture timestamps do not match collector report.")
    if len({row.get("source_record_id") for row in rows}) != len(rows):
        raise ValueError("CSV contains duplicate source_record_id values.")
    if any(not row.get("source_record_id") for row in rows):
        raise ValueError("CSV contains a missing source_record_id.")

    day_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "provider": "prop_line",
        "captured_at_utc": captured_text,
        "observations_file": csv_target.name,
        "observations_sha256": digest,
        "observation_rows": len(rows),
        "unique_source_record_ids": len(rows),
        "events_received": report.get("events_received"),
        "events_reconciled": report.get("events_reconciled"),
        "conventional_books_seen": report.get("conventional_books_seen", []),
        "collector_status": report.get("status"),
        "status": "ARCHIVED",
        "betting_status": "NO_BET",
    }
    manifest_text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"

    # Check both paths before writing; exclusive creation prevents replacement.
    if csv_target.exists() or manifest_target.exists():
        if (csv_target.is_file() and manifest_target.is_file()
                and csv_target.read_bytes() == csv_bytes
                and manifest_target.read_text(encoding="utf-8") == manifest_text):
            return {**manifest, "status": "ALREADY_ARCHIVED", "archive_modified": False}
        raise FileExistsError("Conflicting existing PropLine archive snapshot; refusing overwrite.")
    with csv_target.open("xb") as handle:
        handle.write(csv_bytes)
    try:
        with manifest_target.open("x", encoding="utf-8") as handle:
            handle.write(manifest_text)
    except Exception:
        # Preserve fail-closed behavior; leave the CSV in place for diagnosis rather
        # than deleting or silently replacing an append-only archive file.
        raise
    return {**manifest, "status": "ARCHIVED", "archive_modified": True}


def audit_archive(
    archive_dir: str | Path = "archive/market/prop_line",
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify every manifest/CSV pair and never mutate archived content."""
    root = Path(archive_dir)
    errors: list[str] = []
    manifests = sorted(root.rglob("*.json")) if root.is_dir() else []
    if not root.is_dir():
        errors.append("ARCHIVE_DIRECTORY_MISSING")
    elif not manifests:
        errors.append("NO_MANIFESTS_FOUND")
    checked = 0
    seen: set[tuple[str, str]] = set()
    for manifest_path in manifests:
        relative = manifest_path.relative_to(root).as_posix()
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"INVALID_MANIFEST: {relative}: {exc}")
            continue
        if not isinstance(manifest, dict):
            errors.append(f"MANIFEST_NOT_OBJECT: {relative}")
            continue
        required = {
            "schema_version", "provider", "captured_at_utc", "observations_file",
            "observations_sha256", "observation_rows", "unique_source_record_ids",
            "status", "betting_status",
        }
        if required - manifest.keys():
            errors.append(f"MANIFEST_FIELDS_MISSING: {relative}")
            continue
        checked += 1
        try:
            captured = _utc(manifest["captured_at_utc"], "captured_at_utc")
            expected_day = (captured.strftime("%Y"), captured.strftime("%m"), captured.strftime("%d"))
            if tuple(manifest_path.relative_to(root).parts[:3]) != expected_day:
                errors.append(f"DATE_DIRECTORY_MISMATCH: {relative}")
        except (TypeError, ValueError):
            errors.append(f"INVALID_CAPTURE_TIME: {relative}")
        key = (manifest.get("captured_at_utc"), manifest.get("observations_sha256"))
        if key in seen:
            errors.append(f"DUPLICATE_MANIFEST: {relative}")
        seen.add(key)
        if (manifest.get("schema_version") != 1 or manifest.get("provider") != "prop_line"
                or manifest.get("status") != "ARCHIVED" or manifest.get("betting_status") != "NO_BET"):
            errors.append(f"INVALID_MANIFEST_METADATA: {relative}")
        digest = manifest.get("observations_sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            errors.append(f"INVALID_SHA256: {relative}")
            continue
        filename = manifest.get("observations_file")
        if not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(".csv"):
            errors.append(f"INVALID_OBSERVATIONS_FILENAME: {relative}")
            continue
        csv_path = manifest_path.parent / filename
        if not csv_path.is_file():
            errors.append(f"OBSERVATIONS_FILE_MISSING: {relative}")
            continue
        data = csv_path.read_bytes()
        if _sha256(data) != digest:
            errors.append(f"OBSERVATIONS_HASH_MISMATCH: {relative}")
            continue
        with csv_path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            rows = list(reader)
            if REQUIRED_CSV_FIELDS - set(reader.fieldnames or []):
                errors.append(f"OBSERVATIONS_FIELDS_MISSING: {relative}")
                continue
        if len(rows) != manifest.get("observation_rows"):
            errors.append(f"OBSERVATION_ROW_COUNT_MISMATCH: {relative}")
        if len({row.get("source_record_id") for row in rows}) != len(rows):
            errors.append(f"DUPLICATE_SOURCE_RECORD_IDS: {relative}")
        if any(row.get("captured_at_utc") != manifest.get("captured_at_utc") for row in rows):
            errors.append(f"CAPTURE_TIMESTAMP_MISMATCH: {relative}")
    reports = {
        "status": "FAILED" if errors else "PASSED",
        "archive_directory": str(root),
        "manifests_found": len(manifests),
        "manifests_checked": checked,
        "error_count": len(errors),
        "errors": errors,
        "archive_modified": False,
        "betting_status": "NO_BET",
    }
    if report_path is not None:
        target = Path(report_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(reports, indent=2) + "\n", encoding="utf-8")
    return reports


def main() -> int:
    parser = argparse.ArgumentParser(description="Archive and audit private PropLine snapshots.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    archive_parser = subparsers.add_parser("archive")
    archive_parser.add_argument("--input", default="data/processed/prop_line_market_observations.csv")
    archive_parser.add_argument("--collector-report", default="data/processed/prop_line_collector_report.json")
    archive_parser.add_argument("--archive-dir", default="archive/market/prop_line")
    audit_parser = subparsers.add_parser("audit")
    audit_parser.add_argument("--archive-dir", default="archive/market/prop_line")
    audit_parser.add_argument("--report", default="data/processed/prop_line_market_archive_integrity_report.json")
    args = parser.parse_args()
    if args.command == "archive":
        result = archive_snapshot(args.input, args.collector_report, args.archive_dir)
        print(json.dumps(result, indent=2))
        return 0
    result = audit_archive(args.archive_dir, args.report)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
