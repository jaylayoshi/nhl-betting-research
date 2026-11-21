"""Independent quality audit for normalized NHL roster-player observations."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .roster_player_observations import OUTPUT_FIELDS

AUDIT_FIELDS = set(OUTPUT_FIELDS)


def _headers(path: str | Path) -> list[str]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path}: missing CSV header")
        return list(reader.fieldnames)


def _read(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path}: missing CSV header")
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def _utc(value: str, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label}: invalid ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{label}: timestamp must explicitly be UTC")
    return parsed


def audit_roster_player_observations(
    history_csv: str | Path,
    observations_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    history = _read(history_csv)
    observations = _read(observations_csv)
    errors: list[str] = []
    if tuple(_headers(observations_csv)) != OUTPUT_FIELDS:
        errors.append("normalized output schema does not exactly match the required fields and order")
    expected: list[dict[str, str]] = []
    seen_team_observations: set[tuple[str, str, str, str]] = set()
    seen_player_observations: set[tuple[str, str, str, str, str]] = set()
    missing = empty = populated = 0

    for n, source in enumerate(history, start=2):
        try:
            capture = _utc(source["captured_at_utc"], f"history row {n} captured_at_utc")
            _utc(source["event_start_utc"], f"history row {n} event_start_utc")
            date.fromisoformat(source["game_date"])
            if not re.fullmatch(r"[1-9][0-9]*", source["game_id"]):
                raise ValueError("game_id must be a positive integer")
            if not source["team_abbrev"] or source["team_abbrev"] != source["team_abbrev"].upper():
                raise ValueError("team abbreviation must be uppercase and nonempty")
            if not source["opponent_abbrev"] or source["opponent_abbrev"] == source["team_abbrev"]:
                raise ValueError("opponent must be nonempty and differ from team")
            if source["participation_confirmation"] != "NOT_ESTABLISHED":
                raise ValueError("source participation status is not NOT_ESTABLISHED")
            if not re.fullmatch(r"[0-9a-fA-F]{64}", source["payload_sha256"]):
                raise ValueError("payload SHA-256 must be 64 hexadecimal characters")
            parsed_url = urlsplit(source["source_url"])
            if parsed_url.scheme != "https" or not parsed_url.hostname:
                raise ValueError("source URL must be HTTPS with a host")
            team_key = (source["snapshot_id"], source["game_id"], source["captured_at_utc"], source["team_abbrev"])
            if team_key in seen_team_observations:
                raise ValueError("duplicate source team observation")
            seen_team_observations.add(team_key)

            status = source["roster_spots_status"]
            if status == "NOT_YET_AVAILABLE":
                missing += 1
                if source["listed_player_ids_json"] or source["listed_player_details_json"]:
                    raise ValueError("missing roster field contains player data")
                continue
            if status != "AVAILABLE":
                raise ValueError(f"unsupported roster status {status!r}")
            ids = json.loads(source["listed_player_ids_json"])
            details = json.loads(source["listed_player_details_json"])
            if not isinstance(ids, list) or not isinstance(details, list):
                raise ValueError("source roster IDs/details must be arrays")
            if any(type(pid) is not int or pid <= 0 for pid in ids) or len(ids) != len(set(ids)):
                raise ValueError("source player IDs must be unique positive integers")
            detail_ids = []
            for detail in details:
                if not isinstance(detail, dict):
                    raise ValueError("source player detail must be an object")
                pid, team_id, pos = detail.get("player_id"), detail.get("team_id"), detail.get("position_code")
                if type(pid) is not int or pid <= 0 or type(team_id) is not int or team_id <= 0:
                    raise ValueError("source player/team IDs must be positive integers")
                if pos not in {"C", "L", "R", "D", "G"}:
                    raise ValueError("source position code is invalid")
                detail_ids.append(pid)
            if len(detail_ids) != len(set(detail_ids)) or set(detail_ids) != set(ids):
                raise ValueError("source detail IDs do not exactly match listed IDs")
            if not details:
                empty += 1
                continue
            populated += 1
            for detail in details:
                pos = detail["position_code"]
                expected.append({
                    "captured_at_utc": source["captured_at_utc"],
                    "game_id": source["game_id"],
                    "game_date": source["game_date"],
                    "event_start_utc": source["event_start_utc"],
                    "team_abbrev": source["team_abbrev"],
                    "opponent_abbrev": source["opponent_abbrev"],
                    "player_id": str(detail["player_id"]),
                    "player_name": str(detail.get("player_name") or "").strip(),
                    "roster_team_id": str(detail["team_id"]),
                    "position_code": pos,
                    "position_group": "goalies" if pos == "G" else "skaters",
                    "sweater_number": "" if detail.get("sweater_number") is None else str(detail["sweater_number"]),
                    "roster_spots_status": "AVAILABLE",
                    "snapshot_id": source["snapshot_id"],
                    "payload_sha256": source["payload_sha256"],
                    "source_url": source["source_url"],
                    "participation_confirmation": "NOT_ESTABLISHED",
                })
        except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
            errors.append(f"history row {n}: {exc}")

    actual_keys: set[tuple[str, str, str, str, str]] = set()
    for n, row in enumerate(observations, start=2):
        try:
            _utc(row["captured_at_utc"], f"output row {n} captured_at_utc")
            _utc(row["event_start_utc"], f"output row {n} event_start_utc")
            key = (row["snapshot_id"], row["game_id"], row["captured_at_utc"], row["team_abbrev"], row["player_id"])
            if key in actual_keys:
                raise ValueError("duplicate snapshot/game/time/team/player observation")
            actual_keys.add(key)
            if row["participation_confirmation"] != "NOT_ESTABLISHED":
                raise ValueError("participation confirmation must remain NOT_ESTABLISHED")
            if row["roster_spots_status"] != "AVAILABLE":
                raise ValueError("normalized player row must originate from AVAILABLE rosterSpots")
        except (KeyError, ValueError) as exc:
            errors.append(f"output row {n}: {exc}")

    expected_sorted = sorted(tuple(row.get(field, "") for field in OUTPUT_FIELDS) for row in expected)
    actual_sorted = sorted(tuple(row.get(field, "") for field in OUTPUT_FIELDS) for row in observations)
    if expected_sorted != actual_sorted:
        errors.append("normalized rows do not exactly reconcile to source roster history")
    if len(actual_keys) != len(observations):
        errors.append("duplicate normalized observation keys detected")

    report = {
        "source_team_observation_rows": len(history),
        "normalized_player_observation_rows": len(observations),
        "expected_player_observation_rows": len(expected),
        "roster_field_missing_observations": missing,
        "explicit_empty_roster_observations": empty,
        "nonempty_roster_observations": populated,
        "unique_normalized_observation_keys": len(actual_keys),
        "source_to_output_reconciliation": "MATCH" if expected_sorted == actual_sorted else "MISMATCH",
        "errors": errors,
        "error_count": len(errors),
        "status": "PASSED" if not errors else "FAILED",
        "betting_status": "NO_BET",
        "limitations": [
            "The audit verifies consistency with captured source history, not NHL source authenticity.",
            "Roster listing does not prove dressing, participation, or starting-goalie status.",
            "The source history itself remains the authority for displayed names and sweater numbers.",
        ],
    }
    path = Path(report_json)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Independently audit normalized NHL roster-player observations.")
    parser.add_argument("--history", default="data/processed/roster_spot_history.csv")
    parser.add_argument("--observations", default="data/processed/roster_player_observations.csv")
    parser.add_argument("--report", default="data/processed/roster_player_observations_quality_report.json")
    args = parser.parse_args()
    report = audit_roster_player_observations(args.history, args.observations, args.report)
    print("NHL roster player-observation quality audit complete.")
    for key in ("source_team_observation_rows", "normalized_player_observation_rows",
                "expected_player_observation_rows", "roster_field_missing_observations",
                "explicit_empty_roster_observations", "nonempty_roster_observations",
                "source_to_output_reconciliation", "error_count", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    if report["errors"]:
        for error in report["errors"]:
            print(f"ERROR: {error}")
        return 1
    print("No participation or starting-goalie status was inferred.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
