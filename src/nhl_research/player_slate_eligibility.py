"""Independent fail-closed gate from reviewed evidence to prospective SOG eligibility.

This module audits the latest source-approved evidence and its freshness against the
current schedule. It never changes the evidence ledger or generates predictions.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEDULE_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_date", "game_id",
    "game_state", "schedule_state", "home_team_abbrev", "away_team_abbrev",
)
EVIDENCE_FIELDS = (
    "game_id", "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
    "player_id", "player_name", "position_group", "participation_status",
    "source_evidence_type", "source_observed_at_utc", "freshness_status",
    "review_priority", "source_url", "source_record_id",
)
CONFIRMATION_EVIDENCE = {"OFFICIAL_GAME_ROSTER", "OFFICIAL_LINEUP_ANNOUNCEMENT"}
OUTPUT_EXTRA = ("sog_eligibility", "eligibility_reason")


def _read(path: str | Path, required: tuple[str, ...], label: str) -> list[dict[str, str]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"{label} CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(required) - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{label} CSV is missing required columns: " + ", ".join(missing))
        return [{field: (row.get(field) or "").strip() for field in required} for row in reader]


def _utc(value: str, label: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"Row {row_number}: invalid {label}.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {label} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def audit_player_slate_eligibility(
    schedule_csv: str | Path,
    freshness_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    schedule_rows = _read(schedule_csv, SCHEDULE_FIELDS, "Schedule")
    evidence_rows = _read(freshness_csv, EVIDENCE_FIELDS, "Freshness evidence")
    schedule_by_game: dict[str, dict[str, str]] = {}
    for number, row in enumerate(schedule_rows, start=2):
        if not all(row.values()):
            raise ValueError(f"Schedule row {number}: required fields must be populated.")
        game_id = row["game_id"]
        if not game_id.isdigit() or int(game_id) <= 0 or game_id in schedule_by_game:
            raise ValueError(f"Schedule row {number}: invalid or duplicate game_id.")
        _utc(row["observed_at_utc"], "schedule observed_at_utc", number)
        _utc(row["event_start_utc"], "schedule event_start_utc", number)
        if row["home_team_abbrev"].upper() == row["away_team_abbrev"].upper():
            raise ValueError(f"Schedule row {number}: home and away teams must differ.")
        schedule_by_game[game_id] = row

    seen: set[tuple[str, str]] = set()
    output: list[dict[str, str]] = []
    reasons: dict[str, int] = {}
    eligible = 0
    for number, row in enumerate(evidence_rows, start=2):
        if not all(row.values()):
            raise ValueError(f"Evidence row {number}: required fields must be populated.")
        key = (row["game_id"], row["player_id"])
        if key in seen:
            raise ValueError(f"Evidence row {number}: duplicate game/player key.")
        seen.add(key)
        if not row["game_id"].isdigit() or not row["player_id"].isdigit():
            raise ValueError(f"Evidence row {number}: game_id and player_id must be numeric.")
        observed = _utc(row["source_observed_at_utc"], "source_observed_at_utc", number)
        event = _utc(row["event_start_utc"], "event_start_utc", number)
        schedule = schedule_by_game.get(row["game_id"])
        reason = "ELIGIBLE_CONFIRMED_SKATER"
        if schedule is None:
            reason = "MISSING_GAME_IN_CURRENT_SCHEDULE"
        else:
            schedule_event = _utc(schedule["event_start_utc"], "schedule event_start_utc", number)
            schedule_observed = _utc(schedule["observed_at_utc"], "schedule observed_at_utc", number)
            if row["game_date"] != schedule["game_date"] or event != schedule_event:
                reason = "GAME_DATE_OR_EVENT_START_MISMATCH"
            elif {row["team_abbrev"].upper(), row["opponent_abbrev"].upper()} != {
                schedule["home_team_abbrev"].upper(), schedule["away_team_abbrev"].upper()
            }:
                reason = "TEAM_PAIR_MISMATCH"
            elif schedule["game_state"].upper() != "FUT" or schedule["schedule_state"].upper() != "OK":
                reason = "SCHEDULE_NOT_FUTURE_OR_OK"
            elif schedule_observed >= schedule_event:
                reason = "SCHEDULE_CAPTURE_NOT_PRE_EVENT"
        if reason == "ELIGIBLE_CONFIRMED_SKATER" and observed >= event:
            reason = "SOURCE_OBSERVATION_NOT_PRE_EVENT"
        if reason == "ELIGIBLE_CONFIRMED_SKATER" and row["participation_status"].upper() != "CONFIRMED":
            reason = "PARTICIPATION_NOT_CONFIRMED"
        if reason == "ELIGIBLE_CONFIRMED_SKATER" and row["position_group"].lower() != "skaters":
            reason = "NOT_A_SKATER"
        if reason == "ELIGIBLE_CONFIRMED_SKATER" and row["source_evidence_type"].upper() not in CONFIRMATION_EVIDENCE:
            reason = "EVIDENCE_TYPE_NOT_GAME_ROSTER_OR_LINEUP"
        if reason == "ELIGIBLE_CONFIRMED_SKATER" and row["freshness_status"].upper() != "FRESH":
            reason = "EVIDENCE_NOT_FRESH"
        if reason == "ELIGIBLE_CONFIRMED_SKATER" and row["review_priority"].upper() != "CURRENT":
            reason = "EVIDENCE_NOT_CURRENT"
        if reason == "ELIGIBLE_CONFIRMED_SKATER" and not row["source_url"].lower().startswith("https://"):
            reason = "SOURCE_URL_NOT_HTTPS"
        if reason == "ELIGIBLE_CONFIRMED_SKATER":
            eligible += 1
        reasons[reason] = reasons.get(reason, 0) + 1
        output.append({**row, "sog_eligibility": "ELIGIBLE" if reason == "ELIGIBLE_CONFIRMED_SKATER" else "EXCLUDED",
                       "eligibility_reason": reason})

    fields = list(EVIDENCE_FIELDS) + list(OUTPUT_EXTRA)
    out = Path(output_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(output)
    report = {
        "schedule_rows": len(schedule_rows),
        "reviewed_evidence_rows": len(evidence_rows),
        "eligible_confirmed_skater_rows": eligible,
        "excluded_rows": len(output) - eligible,
        "eligibility_reason_counts": dict(sorted(reasons.items())),
        "output_rows": len(output),
        "permanent_ledger_modified": False,
        "status": "NO_ELIGIBLE_CONFIRMED_SKATERS" if not eligible else "ELIGIBILITY_AUDIT_COMPLETE",
        "betting_status": "NO_BET",
        "limitations": [
            "Only the latest source-approved observation per game/player is supplied by the upstream evidence gate; later unverified observations supersede earlier claims there.",
            "Only fresh, current, explicitly CONFIRMED skater evidence from an official game roster or official lineup announcement can pass.",
            "The upstream human review is an attestation, not independent authentication or proof of actual participation.",
            "This audit does not promote evidence, modify the permanent ledger, create predictions, or authorize a wager.",
        ],
    }
    Path(report_json).parent.mkdir(parents=True, exist_ok=True)
    Path(report_json).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "reviewed_evidence_rows": len(evidence_rows),
        "eligible_confirmed_skater_rows": eligible,
        "excluded_rows": len(output) - eligible,
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Independently audit reviewed evidence before SOG slate eligibility.")
    parser.add_argument("--schedule", default="data/processed/monitor_schedule.csv")
    parser.add_argument("--freshness", default="data/processed/player_evidence_freshness.csv")
    parser.add_argument("--output", default="data/processed/player_slate_eligibility.csv")
    parser.add_argument("--report", default="data/processed/player_slate_eligibility_report.json")
    args = parser.parse_args()
    result = audit_player_slate_eligibility(args.schedule, args.freshness, args.output, args.report)
    print("Prospective player-slate eligibility audit complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("No evidence was promoted and no predictions or betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
