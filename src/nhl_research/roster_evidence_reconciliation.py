"""Cross-check reviewed player evidence against NHL source-listed roster IDs.

An ID/team/game match is identity consistency only. It never proves participation.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OUTPUT_FIELDS = (
    "game_id", "game_date", "event_start_utc", "player_id", "player_name",
    "team_abbrev", "opponent_abbrev", "position_group", "participation_status",
    "evidence_observed_at_utc", "evidence_source_type", "evidence_source_record_id",
    "roster_observed_at_utc", "roster_spots_status", "roster_identity_status",
    "roster_team_abbrev", "roster_listed_player_count", "source_list_position_known",
    "identity_consistency_only", "participation_confirmation",
    "roster_player_name", "roster_position_code", "roster_team_id",
    "name_consistency_status", "position_consistency_status",
)
STATUSES = {
    "MATCHED_TEMPORALLY_ORDERED", "MATCHED_ROSTER_CAPTURED_AFTER_EVIDENCE",
    "TEAM_MISMATCH", "EVIDENCE_ID_NOT_IN_LATEST_ROSTER",
    "NOT_LISTED_IN_EMPTY_SOURCE_LIST", "ROSTER_FIELD_NOT_AVAILABLE",
    "NO_ROSTER_OBSERVATION", "ROSTER_ID_WITHOUT_EVIDENCE",
}


def _read(path: str | Path, required: set[str]) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{path} is missing required columns: {', '.join(missing)}")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def reconcile_roster_evidence(
    schedule_csv: str | Path,
    roster_history_csv: str | Path,
    approved_evidence_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    schedule_rows = _read(schedule_csv, {
        "game_id", "game_date", "event_start_utc", "home_team_abbrev", "away_team_abbrev",
    })
    schedules: dict[str, dict[str, str]] = {}
    for row in schedule_rows:
        gid = row["game_id"]
        if not gid or gid in schedules:
            raise ValueError("Schedule contains a missing or duplicate game_id.")
        if row["home_team_abbrev"] == row["away_team_abbrev"]:
            raise ValueError(f"Schedule game {gid} has identical home and away teams.")
        schedules[gid] = row

    history_rows = _read(roster_history_csv, {
        "captured_at_utc", "game_id", "game_date", "event_start_utc",
        "team_abbrev", "opponent_abbrev", "roster_spots_status",
        "listed_player_count", "listed_player_ids_json", "listed_player_details_json", "snapshot_id",
    })
    latest_roster: dict[tuple[str, str], dict[str, Any]] = {}
    for row in history_rows:
        gid, team = row["game_id"], row["team_abbrev"]
        if gid not in schedules:
            continue
        game = schedules[gid]
        if row["game_date"] != game["game_date"] or row["event_start_utc"] != game["event_start_utc"]:
            raise ValueError(f"Roster history game identity mismatch for game {gid}.")
        expected_opponent = (
            game["away_team_abbrev"] if team == game["home_team_abbrev"]
            else game["home_team_abbrev"] if team == game["away_team_abbrev"] else ""
        )
        if not expected_opponent or row["opponent_abbrev"] != expected_opponent:
            raise ValueError(f"Roster history team pairing mismatch for game {gid}.")
        if row["roster_spots_status"] not in {"AVAILABLE", "NOT_YET_AVAILABLE"}:
            raise ValueError(f"Unsupported roster_spots_status for game {gid}.")
        ids: set[int] = set()
        details: dict[int, dict[str, Any]] = {}
        if row["roster_spots_status"] == "AVAILABLE":
            try:
                raw_ids = json.loads(row["listed_player_ids_json"])
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid roster player ID JSON for game {gid}.") from exc
            if not isinstance(raw_ids, list):
                raise ValueError(f"Roster player IDs must be an array for game {gid}.")
            for value in raw_ids:
                if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value in ids:
                    raise ValueError(f"Invalid or duplicate roster player ID for game {gid}.")
                ids.add(value)
            try:
                raw_details = json.loads(row["listed_player_details_json"])
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid roster player details JSON for game {gid}.") from exc
            if not isinstance(raw_details, list):
                raise ValueError(f"Roster player details must be an array for game {gid}.")
            for detail in raw_details:
                if not isinstance(detail, dict):
                    raise ValueError(f"Roster player detail must be an object for game {gid}.")
                detail_id = detail.get("player_id")
                if isinstance(detail_id, bool) or not isinstance(detail_id, int) or detail_id not in ids or detail_id in details:
                    raise ValueError(f"Invalid or duplicate roster detail player ID for game {gid}.")
                if detail.get("position_code") not in {"C", "L", "R", "D", "G"}:
                    raise ValueError(f"Invalid roster detail position for game {gid}.")
                details[detail_id] = detail
            if set(details) != ids:
                raise ValueError(f"Roster player details do not cover roster IDs for game {gid}.")
        key = (gid, team)
        old = latest_roster.get(key)
        if old is None or row["captured_at_utc"] > old["captured_at_utc"]:
            latest_roster[key] = {
                **row, "_ids": ids, "_details": details,
            }

    evidence_rows = _read(approved_evidence_csv, {
        "observed_at_utc", "game_id", "game_date", "event_start_utc",
        "team_abbrev", "opponent_abbrev", "player_id", "player_name",
        "position_group", "participation_status", "source_evidence_type",
        "source_record_id",
    })
    latest_evidence: dict[tuple[str, int], dict[str, str]] = {}
    for row in evidence_rows:
        gid = row["game_id"]
        if gid not in schedules:
            continue
        game = schedules[gid]
        if row["game_date"] != game["game_date"] or row["event_start_utc"] != game["event_start_utc"]:
            raise ValueError(f"Evidence game identity mismatch for game {gid}.")
        if row["team_abbrev"] not in {game["home_team_abbrev"], game["away_team_abbrev"]}:
            raise ValueError(f"Evidence team is not in scheduled game {gid}.")
        expected_opponent = (
            game["away_team_abbrev"] if row["team_abbrev"] == game["home_team_abbrev"]
            else game["home_team_abbrev"]
        )
        if row["opponent_abbrev"] != expected_opponent:
            raise ValueError(f"Evidence team/opponent pairing mismatch for game {gid}.")
        try:
            pid = int(row["player_id"])
            observed = datetime.fromisoformat(row["observed_at_utc"].replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid evidence player ID or timestamp for game {gid}.") from exc
        if pid <= 0 or observed.tzinfo is None or observed.utcoffset() is None or observed.utcoffset().total_seconds() != 0:
            raise ValueError(f"Evidence player ID and observation timestamp must be valid UTC for game {gid}.")
        key = (gid, pid)
        prior = latest_evidence.get(key)
        if prior is None or row["observed_at_utc"] > prior["observed_at_utc"]:
            latest_evidence[key] = row

    output: list[dict[str, Any]] = []
    counts: dict[str, int] = {status: 0 for status in STATUSES}
    emitted_evidence: set[tuple[str, int]] = set()

    def emit(row: dict[str, Any], status: str, roster: dict[str, Any] | None,
             roster_team: str = "") -> None:
        counts[status] += 1
        output.append({
            "game_id": row["game_id"], "game_date": row["game_date"],
            "event_start_utc": row["event_start_utc"], "player_id": row["player_id"],
            "player_name": row.get("player_name", ""),
            "team_abbrev": row["team_abbrev"], "opponent_abbrev": row["opponent_abbrev"],
            "position_group": row.get("position_group", ""),
            "participation_status": row.get("participation_status", ""),
            "evidence_observed_at_utc": row.get("observed_at_utc", ""),
            "evidence_source_type": row.get("source_evidence_type", ""),
            "evidence_source_record_id": row.get("source_record_id", ""),
            "roster_observed_at_utc": roster.get("captured_at_utc", "") if roster else "",
            "roster_spots_status": roster.get("roster_spots_status", "NO_OBSERVATION") if roster else "NO_OBSERVATION",
            "roster_identity_status": status, "roster_team_abbrev": roster_team,
            "roster_listed_player_count": roster.get("listed_player_count", "") if roster else "",
            "source_list_position_known": "YES" if roster and str(row.get("player_id", "")).isdigit() and int(row["player_id"]) in roster.get("_details", {}) else "NO",
            "identity_consistency_only": "YES" if status.startswith("MATCHED") else "NO",
            "participation_confirmation": "NOT_ESTABLISHED",
            "roster_player_name": roster.get("_details", {}).get(int(row["player_id"]), {}).get("player_name", "") if roster and str(row.get("player_id", "")).isdigit() else "",
            "roster_position_code": roster.get("_details", {}).get(int(row["player_id"]), {}).get("position_code", "") if roster and str(row.get("player_id", "")).isdigit() else "",
            "roster_team_id": roster.get("_details", {}).get(int(row["player_id"]), {}).get("team_id", "") if roster and str(row.get("player_id", "")).isdigit() else "",
            "name_consistency_status": (
                "UNKNOWN" if not roster or int(row["player_id"]) not in roster.get("_details", {})
                else "MATCH" if not row.get("player_name") or str(row["player_name"]).casefold().strip() == str(roster["_details"][int(row["player_id"])].get("player_name", "")).casefold().strip()
                else "MISMATCH"
            ),
            "position_consistency_status": (
                "UNKNOWN" if not roster or int(row["player_id"]) not in roster.get("_details", {})
                else "MATCH" if (
                    (row.get("position_group") == "goalies" and roster["_details"][int(row["player_id"])]["position_code"] == "G")
                    or (row.get("position_group") == "skaters" and roster["_details"][int(row["player_id"])]["position_code"] in {"C", "L", "R", "D"})
                ) else "MISMATCH"
            ),
        })

    for (gid, pid), evidence in sorted(latest_evidence.items()):
        team = evidence["team_abbrev"]
        roster = latest_roster.get((gid, team))
        other_team = (
            schedules[gid]["away_team_abbrev"] if team == schedules[gid]["home_team_abbrev"]
            else schedules[gid]["home_team_abbrev"]
        )
        opposing_roster = latest_roster.get((gid, other_team))
        opposing_has_id = bool(opposing_roster and opposing_roster["roster_spots_status"] == "AVAILABLE" and pid in opposing_roster["_ids"])
        if opposing_has_id:
            status, roster_team = "TEAM_MISMATCH", other_team
            selected_roster = opposing_roster
        elif roster is None:
            status, roster_team, selected_roster = "NO_ROSTER_OBSERVATION", "", None
        elif roster["roster_spots_status"] == "NOT_YET_AVAILABLE":
            status, roster_team, selected_roster = "ROSTER_FIELD_NOT_AVAILABLE", team, roster
        elif pid not in roster["_ids"]:
            status = "NOT_LISTED_IN_EMPTY_SOURCE_LIST" if not roster["_ids"] else "EVIDENCE_ID_NOT_IN_LATEST_ROSTER"
            roster_team, selected_roster = team, roster
        elif roster["captured_at_utc"] < evidence["observed_at_utc"]:
            status, roster_team, selected_roster = "MATCHED_TEMPORALLY_ORDERED", team, roster
        else:
            status, roster_team, selected_roster = "MATCHED_ROSTER_CAPTURED_AFTER_EVIDENCE", team, roster
        emit(evidence | {"player_id": pid}, status, selected_roster, roster_team)
        emitted_evidence.add((gid, pid))

    for (gid, team), roster in sorted(latest_roster.items()):
        if roster["roster_spots_status"] != "AVAILABLE":
            continue
        opponent = roster["opponent_abbrev"]
        for pid in sorted(roster["_ids"]):
            if (gid, pid) in latest_evidence:
                continue
            row = {
                "game_id": gid, "game_date": roster["game_date"],
                "event_start_utc": roster["event_start_utc"], "player_id": pid,
                "team_abbrev": team, "opponent_abbrev": opponent,
            }
            detail = roster.get("_details", {}).get(pid, {})
            row["player_name"] = detail.get("player_name", "")
            row["position_group"] = "goalies" if detail.get("position_code") == "G" else "skaters"
            emit(row, "ROSTER_ID_WITHOUT_EVIDENCE", roster, team)

    output.sort(key=lambda r: (r["event_start_utc"], r["game_id"], int(r["player_id"]), r["team_abbrev"]))
    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)

    report = {
        "scheduled_games": len(schedules),
        "latest_roster_team_observations": len(latest_roster),
        "latest_evidence_player_game_rows": len(latest_evidence),
        "reconciliation_rows": len(output),
        "status_counts": counts,
        "matched_identity_rows": counts["MATCHED_TEMPORALLY_ORDERED"] + counts["MATCHED_ROSTER_CAPTURED_AFTER_EVIDENCE"],
        "team_mismatch_rows": counts["TEAM_MISMATCH"],
        "evidence_not_in_latest_roster_rows": counts["EVIDENCE_ID_NOT_IN_LATEST_ROSTER"] + counts["NOT_LISTED_IN_EMPTY_SOURCE_LIST"],
        "roster_ids_without_evidence_rows": counts["ROSTER_ID_WITHOUT_EVIDENCE"],
        "player_name_mismatch_rows": sum(r["name_consistency_status"] == "MISMATCH" for r in output),
        "position_group_mismatch_rows": sum(r["position_consistency_status"] == "MISMATCH" for r in output),
        "status": "ROSTER_EVIDENCE_RECONCILED" if output else "NO_COMPARABLE_ROSTER_EVIDENCE",
        "betting_status": "NO_BET",
        "limitations": [
            "A matching player ID, game, and team establishes identity consistency only; it does not prove participation.",
            "A roster observation captured after the evidence observation is explicitly marked and is not backdated.",
            "Roster names and position codes are compared as identity diagnostics only; formatting differences can create false name mismatch flags.",
            "Position-family matches do not establish that a player dressed or that a goalie started.",
            "Missing rosterSpots fields, explicit empty arrays, and no captures remain distinct.",
            "Roster-only rows are not classified as confirmed, expected, questionable, or out.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Reconcile NHL roster IDs with reviewed player evidence.")
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--roster-history", required=True)
    parser.add_argument("--approved-evidence", required=True)
    parser.add_argument("--output", default="data/processed/roster_evidence_reconciliation.csv")
    parser.add_argument("--report", default="data/processed/roster_evidence_reconciliation_report.json")
    args = parser.parse_args()
    report = reconcile_roster_evidence(args.schedule, args.roster_history, args.approved_evidence,
                                       args.output, args.report)
    print("NHL roster/evidence identity reconciliation complete.")
    print(f"scheduled_games: {report['scheduled_games']}")
    print(f"latest_roster_team_observations: {report['latest_roster_team_observations']}")
    print(f"latest_evidence_player_game_rows: {report['latest_evidence_player_game_rows']}")
    print(f"reconciliation_rows: {report['reconciliation_rows']}")
    print(f"status_counts: {json.dumps(report['status_counts'], sort_keys=True)}")
    print(f"status: {report['status']}")
    print(f"betting_status: {report['betting_status']}")
    print("Identity matches do not establish participation or starting-goalie status.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
