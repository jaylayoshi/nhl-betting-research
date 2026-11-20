"""Build an auditable game-level ledger from a captured NHL schedule response.

Schedule rows describe what the source reported at retrieval time. They do not
establish historical availability before that timestamp or player participation.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FIELDS = (
    "observed_at_utc", "event_start_utc", "game_date", "game_id",
    "season", "game_type", "game_state", "schedule_state",
    "home_team_id", "home_team_abbrev", "away_team_id", "away_team_abbrev",
    "venue", "source_url", "source_record_id",
)


def _utc(value: str, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty ISO-8601 timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include an explicit timezone.")
    if parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must be expressed in UTC.")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def build_schedule_rows(payload: dict[str, Any], retrieved_at: str,
                        source_url: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("gameWeek"), list):
        raise ValueError("Schedule payload must contain a gameWeek array.")
    observed = _utc(retrieved_at, "retrieved_at")
    if not source_url.startswith("https://"):
        raise ValueError("source_url must use HTTPS.")
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for day_index, day in enumerate(payload["gameWeek"]):
        if not isinstance(day, dict) or not isinstance(day.get("games"), list):
            raise ValueError(f"gameWeek entry {day_index} must contain a games array.")
        game_date = day.get("date")
        try:
            datetime.strptime(game_date or "", "%Y-%m-%d")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"gameWeek entry {day_index} has an invalid date.") from exc
        for game_index, game in enumerate(day["games"]):
            label = f"gameWeek entry {day_index}, game {game_index}"
            if not isinstance(game, dict):
                raise ValueError(f"{label} must be an object.")
            game_id = game.get("id")
            if isinstance(game_id, bool) or not isinstance(game_id, int) or game_id <= 0:
                raise ValueError(f"{label} has an invalid game ID.")
            if game_id in seen:
                raise ValueError(f"Duplicate game ID in schedule: {game_id}.")
            seen.add(game_id)
            try:
                start = _utc(game.get("startTimeUTC", ""), f"{label} startTimeUTC")
            except ValueError as exc:
                raise ValueError(str(exc)) from exc
            home, away = game.get("homeTeam"), game.get("awayTeam")
            if not isinstance(home, dict) or not isinstance(away, dict):
                raise ValueError(f"{label} is missing home/away team objects.")
            home_abbrev, away_abbrev = home.get("abbrev"), away.get("abbrev")
            if not isinstance(home_abbrev, str) or not home_abbrev.strip():
                raise ValueError(f"{label} is missing home team abbreviation.")
            if not isinstance(away_abbrev, str) or not away_abbrev.strip():
                raise ValueError(f"{label} is missing away team abbreviation.")
            if home_abbrev.strip().upper() == away_abbrev.strip().upper():
                raise ValueError(f"{label} has identical home and away teams.")
            home_id, away_id = home.get("id"), away.get("id")
            if (isinstance(home_id, bool) or not isinstance(home_id, int) or home_id <= 0
                    or isinstance(away_id, bool) or not isinstance(away_id, int) or away_id <= 0):
                raise ValueError(f"{label} has invalid team IDs.")
            venue = game.get("venue")
            venue_name = venue.get("default", "") if isinstance(venue, dict) else ""
            rows.append({
                "observed_at_utc": observed,
                "event_start_utc": start,
                "game_date": game_date,
                "game_id": game_id,
                "season": game.get("season", ""),
                "game_type": game.get("gameType", ""),
                "game_state": game.get("gameState", ""),
                "schedule_state": game.get("gameScheduleState", ""),
                "home_team_id": home_id,
                "home_team_abbrev": home_abbrev.strip().upper(),
                "away_team_id": away_id,
                "away_team_abbrev": away_abbrev.strip().upper(),
                "venue": venue_name,
                "source_url": source_url,
                "source_record_id": str(game_id),
            })
    return rows


def audit_schedule_payload(payload: dict[str, Any], retrieved_at: str,
                           source_url: str, output_csv: str | Path,
                           report_json: str | Path) -> dict[str, Any]:
    rows = build_schedule_rows(payload, retrieved_at, source_url)
    output = Path(output_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    dates = sorted({row["game_date"] for row in rows})
    report = {
        "input_game_rows": sum(len(day["games"]) for day in payload["gameWeek"]),
        "audited_game_rows": len(rows),
        "unique_game_ids": len({row["game_id"] for row in rows}),
        "game_dates": dates,
        "first_event_start_utc": min((r["event_start_utc"] for r in rows), default=None),
        "last_event_start_utc": max((r["event_start_utc"] for r in rows), default=None),
        "observed_at_utc": _utc(retrieved_at, "retrieved_at"),
        "source_url": source_url,
        "status": "SCHEDULE_AUDITED" if rows else "NO_SCHEDULE_DATA",
        "betting_status": "NO_BET",
        "limitations": [
            "Rows reflect the schedule response at observed_at_utc; they are not historical proof of earlier schedule availability.",
            "Schedule presence does not confirm player participation, lineup status, or player eligibility.",
            "A schedule change or postponement requires a later timestamped observation; prior snapshots must remain preserved.",
            "This ledger does not generate player features, probabilities, expected value, or betting recommendations.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "input_game_rows": report["input_game_rows"],
        "audited_game_rows": len(rows),
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit an NHL schedule response JSON file.")
    parser.add_argument("--input", required=True, help="Captured schedule JSON payload.")
    parser.add_argument("--observed-at-utc", required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--output", default="data/processed/upcoming_schedule.csv")
    parser.add_argument("--report", default="data/processed/upcoming_schedule_report.json")
    args = parser.parse_args()
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = audit_schedule_payload(payload, args.observed_at_utc, args.source_url,
                                    args.output, args.report)
    print("Prospective NHL schedule audit complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("No player projections or betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
