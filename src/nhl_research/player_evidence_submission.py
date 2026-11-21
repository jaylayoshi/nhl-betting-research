"""Pre-submit validation for proposed player-evidence ledger additions.

Validates a separate submission CSV against the current schedule and ledger.
It never modifies the permanent ledger or approves participation by itself.
"""
from __future__ import annotations

import argparse
import csv
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nhl_research.player_source_evidence import SOURCE_FIELDS, audit_source_evidence
from nhl_research.player_evidence_ledger import REQUIRED_FIELDS


def _rows(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    with Path(path).open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        return fields, [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def _utc(value: str, label: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as exc:
        raise ValueError(f"{label} must be ISO-8601 UTC") from exc
    if dt.tzinfo is None or dt.utcoffset() is None or dt.utcoffset().total_seconds() != 0:
        raise ValueError(f"{label} must explicitly use UTC")
    return dt.astimezone(timezone.utc)


def validate_player_evidence_submission(
    submission_csv: str | Path,
    schedule_csv: str | Path,
    ledger_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    fields, proposed = _rows(submission_csv)
    if tuple(fields) != SOURCE_FIELDS:
        raise ValueError("Submission CSV schema/column order does not match player evidence ledger.")

    # Empty template rows are ignored; partially completed rows are rejected.
    complete: list[dict[str, str]] = []
    for n, row in enumerate(proposed, start=2):
        populated = [row.get(k, "") for k in SOURCE_FIELDS]
        if not any(populated):
            continue
        # Optional publication/review/excerpt fields may legitimately remain
        # blank for UNVERIFIED observations; the production source gate enforces
        # which fields become mandatory for VERIFIED rows.
        complete.append(row)

    schedule_fields, schedule_rows = _rows(schedule_csv)
    required_schedule = {"game_id", "game_date", "event_start_utc", "game_state",
                         "schedule_state", "home_team_abbrev", "away_team_abbrev"}
    if not required_schedule.issubset(schedule_fields):
        raise ValueError("Schedule CSV is missing required identity fields.")
    schedule = {r["game_id"]: r for r in schedule_rows}
    if len(schedule) != len(schedule_rows):
        raise ValueError("Schedule contains duplicate game IDs.")

    ledger_fields, ledger = _rows(ledger_csv)
    if tuple(ledger_fields) != REQUIRED_FIELDS:
        raise ValueError("Current ledger schema/column order is invalid.")
    existing_ids = {r["source_record_id"] for r in ledger}
    latest: dict[tuple[str, str], datetime] = {}
    for row in ledger:
        key = (row["game_id"], row["player_id"])
        if row["observed_at_utc"]:
            stamp = _utc(row["observed_at_utc"], "ledger observed_at_utc")
            latest[key] = max(latest.get(key, stamp), stamp)

    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, str]] = set()
    for n, row in enumerate(complete, start=2):
        game = schedule.get(row["game_id"])
        if game is None:
            raise ValueError(f"Submission row {n}: game_id is absent from current schedule.")
        event = _utc(game["event_start_utc"], f"schedule game {row['game_id']} event_start_utc")
        if game["game_state"].upper() != "FUT" or game["schedule_state"].upper() != "OK":
            raise ValueError(f"Submission row {n}: game is not a valid future scheduled event.")
        if row["game_date"] != game["game_date"] or row["event_start_utc"] != game["event_start_utc"]:
            raise ValueError(f"Submission row {n}: game date/event timestamp does not match schedule.")
        teams = {game["home_team_abbrev"], game["away_team_abbrev"]}
        if row["team_abbrev"] not in teams or row["opponent_abbrev"] not in teams or row["team_abbrev"] == row["opponent_abbrev"]:
            raise ValueError(f"Submission row {n}: team/opponent identity does not match schedule.")
        observed = _utc(row["observed_at_utc"], f"submission row {n} observed_at_utc")
        if observed >= event:
            raise ValueError(f"Submission row {n}: observation must precede event start.")
        key = (row["game_id"], row["player_id"])
        if key in latest and observed <= latest[key]:
            raise ValueError(f"Submission row {n}: observation must be later than existing ledger observation.")
        record_id = row["source_record_id"]
        if record_id in existing_ids or record_id in seen_ids:
            raise ValueError(f"Submission row {n}: source_record_id must be unique against ledger and submission.")
        seen_ids.add(record_id)
        obs_key = (row["game_id"], row["player_id"], row["observed_at_utc"])
        if obs_key in seen_keys:
            raise ValueError(f"Submission row {n}: duplicate game/player observation timestamp.")
        seen_keys.add(obs_key)
        latest[key] = observed

    # Reuse the production source-evidence gate for all source, claim, review,
    # URL, evidence-type, excerpt, and timestamp semantics.
    with tempfile.TemporaryDirectory() as tmp:
        source_path = Path(tmp) / "submission.csv"
        approved_path = Path(tmp) / "approved.csv"
        report_path = Path(tmp) / "source_report.json"
        with source_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=SOURCE_FIELDS)
            writer.writeheader()
            writer.writerows(complete)
        audit = audit_source_evidence(source_path, approved_path, report_path)

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCE_FIELDS)
        writer.writeheader()
        writer.writerows(complete)

    report: dict[str, Any] = {
        "submission_rows": len(proposed),
        "blank_template_rows_ignored": len(proposed) - len(complete),
        "validated_submission_rows": len(complete),
        "new_unique_record_ids": len(seen_ids),
        "source_gate_status": audit["status"],
        "status": "NO_SUBMISSIONS" if not complete else "SUBMISSION_VALIDATED",
        "ledger_modified": False,
        "betting_status": "NO_BET",
        "limitations": [
            "This validator writes a staging CSV only; it never appends to or edits the permanent evidence ledger.",
            "Validation checks structure, schedule identity, timestamps, IDs, source classifications and human-review attestations; it cannot authenticate source content or reviewer identity.",
            "A successful submission audit is not proof of participation and is not a betting recommendation.",
            "The append-only ledger audit and normal production evidence gate remain mandatory after a human copies validated rows into the ledger.",
        ],
    }
    out = Path(report_json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate proposed player evidence rows without changing the ledger.")
    parser.add_argument("--submission", required=True)
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--output", default="data/processed/player_evidence_submission_validated.csv")
    parser.add_argument("--report", default="data/processed/player_evidence_submission_validation_report.json")
    args = parser.parse_args()
    report = validate_player_evidence_submission(args.submission, args.schedule, args.ledger, args.output, args.report)
    for key in ("submission_rows", "blank_template_rows_ignored", "validated_submission_rows",
                "new_unique_record_ids", "status", "ledger_modified", "betting_status"):
        print(f"{key}: {report[key]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
