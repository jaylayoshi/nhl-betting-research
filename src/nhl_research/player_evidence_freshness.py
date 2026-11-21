"""Audit freshness of reviewed NHL player-source evidence without changing status."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

INPUT_FIELDS = {
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "participation_status", "source_evidence_type",
    "source_url", "source_record_id",
}
OUTPUT_FIELDS = [
    "game_id", "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
    "player_id", "player_name", "position_group", "participation_status",
    "source_evidence_type", "source_review_status", "source_observed_at_utc",
    "reviewed_at_utc", "source_age_minutes", "minutes_until_event",
    "freshness_status", "review_priority", "source_url", "source_record_id",
]


def _read(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not INPUT_FIELDS.issubset(reader.fieldnames):
            raise ValueError("Approved evidence CSV is missing required fields")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def _utc(value: str, label: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{label} must be an ISO-8601 UTC timestamp") from exc
    if result.tzinfo is None or result.utcoffset() is None or result.utcoffset().total_seconds() != 0:
        raise ValueError(f"{label} must explicitly use UTC")
    return result.astimezone(timezone.utc)


def audit_player_evidence_freshness(
    evidence_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
    now_utc: datetime | None = None,
    stale_after_minutes: int = 60,
    priority_window_hours: int = 6,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None or now.utcoffset().total_seconds() != 0:
        raise ValueError("now_utc must be timezone-aware UTC")
    now = now.astimezone(timezone.utc)
    if isinstance(stale_after_minutes, bool) or not isinstance(stale_after_minutes, int) or stale_after_minutes <= 0:
        raise ValueError("stale_after_minutes must be a positive integer")
    if isinstance(priority_window_hours, bool) or not isinstance(priority_window_hours, int) or priority_window_hours <= 0:
        raise ValueError("priority_window_hours must be a positive integer")

    rows = _read(evidence_csv)
    output: list[dict[str, Any]] = []
    for number, row in enumerate(rows, start=2):
        observed = _utc(row["observed_at_utc"], f"row {number} observed_at_utc")
        event = _utc(row["event_start_utc"], f"row {number} event_start_utc")
        reviewed_value = row.get("reviewed_at_utc", "")
        reviewed = _utc(reviewed_value, f"row {number} reviewed_at_utc") if reviewed_value else None
        if observed >= event or (reviewed and reviewed >= event):
            raise ValueError(f"row {number}: evidence and review must precede event start")
        if observed > now or (reviewed and reviewed > now):
            raise ValueError(f"row {number}: evidence/review timestamp is in the future")
        if not row["game_id"].isdigit() or int(row["game_id"]) <= 0 or not row["player_id"].isdigit() or int(row["player_id"]) <= 0:
            raise ValueError(f"row {number}: game_id and player_id must be positive integers")
        age = max(0.0, (now - observed).total_seconds() / 60)
        until = (event - now).total_seconds() / 60
        if until <= 0:
            freshness, priority = "EVENT_STARTED", "CLOSED"
        elif age > stale_after_minutes:
            freshness = "STALE"
            priority = "REVIEW_NOW" if until <= priority_window_hours * 60 else "REVIEW_BEFORE_GAME"
        else:
            freshness, priority = "FRESH", "CURRENT"
        output.append({
            "game_id": row["game_id"], "game_date": row["game_date"],
            "event_start_utc": row["event_start_utc"], "team_abbrev": row["team_abbrev"],
            "opponent_abbrev": row["opponent_abbrev"], "player_id": row["player_id"],
            "player_name": row["player_name"], "position_group": row["position_group"],
            "participation_status": row["participation_status"],
            "source_evidence_type": row["source_evidence_type"],
            "source_review_status": row.get("source_review_status", "APPROVED_BY_UPSTREAM_GATE"),
            "source_observed_at_utc": row["observed_at_utc"],
            "reviewed_at_utc": reviewed_value,
            "source_age_minutes": round(age, 2), "minutes_until_event": round(until, 2),
            "freshness_status": freshness, "review_priority": priority,
            "source_url": row["source_url"], "source_record_id": row["source_record_id"],
        })

    output.sort(key=lambda r: (r["event_start_utc"], r["game_id"], r["player_id"]))
    path = Path(output_csv)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)
    freshness_counts = {s: sum(r["freshness_status"] == s for r in output)
                        for s in ("FRESH", "STALE", "EVENT_STARTED")}
    priority_counts = {s: sum(r["review_priority"] == s for r in output)
                       for s in ("CURRENT", "REVIEW_BEFORE_GAME", "REVIEW_NOW", "CLOSED")}
    report = {
        "input_rows": len(rows), "audited_rows": len(output),
        "stale_after_minutes": stale_after_minutes,
        "priority_window_hours": priority_window_hours,
        "freshness_status_counts": freshness_counts,
        "review_priority_counts": priority_counts,
        "stale_confirmed_rows": sum(r["freshness_status"] == "STALE" and r["participation_status"] == "CONFIRMED" for r in output),
        "status": "PLAYER_EVIDENCE_FRESHNESS_AUDITED" if rows else "NO_PLAYER_EVIDENCE_TO_AUDIT",
        "betting_status": "NO_BET",
        "limitations": [
            "Age is measured from the source observation timestamp, not the source publication timestamp.",
            "Freshness thresholds are review conventions, not proof that a claim is true or false.",
            "A stale confirmation is flagged for human review; participation status is never changed automatically.",
            "No player is promoted, downgraded, scratched, or assigned a starting-goalie status by this audit.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit freshness of reviewed NHL player-source evidence.")
    parser.add_argument("--input", default="data/processed/pregame_player_slate_source_approved.csv")
    parser.add_argument("--output", default="data/processed/player_evidence_freshness.csv")
    parser.add_argument("--report", default="data/processed/player_evidence_freshness_report.json")
    parser.add_argument("--stale-after-minutes", type=int, default=60)
    parser.add_argument("--priority-window-hours", type=int, default=6)
    args = parser.parse_args()
    report = audit_player_evidence_freshness(
        args.input, args.output, args.report,
        stale_after_minutes=args.stale_after_minutes,
        priority_window_hours=args.priority_window_hours,
    )
    print("NHL player evidence freshness audit complete.")
    for key in ("input_rows", "audited_rows", "freshness_status_counts",
                "review_priority_counts", "stale_confirmed_rows", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Evidence freshness is a human-review signal; participation status was not changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
