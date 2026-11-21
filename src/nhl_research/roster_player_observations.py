"""Normalize NHL rosterSpots history into player-level source observations.

Each output row is one player in one captured team/game roster observation.
Roster listing is not proof of participation or starting-goalie status.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

OUTPUT_FIELDS = (
    "captured_at_utc", "game_id", "game_date", "event_start_utc",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "roster_team_id", "position_code", "position_group", "sweater_number",
    "roster_spots_status", "snapshot_id", "payload_sha256", "source_url",
    "participation_confirmation",
)


def _read_history(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {
            "captured_at_utc", "game_id", "game_date", "event_start_utc",
            "team_abbrev", "opponent_abbrev", "roster_spots_status",
            "listed_player_ids_json", "listed_player_details_json",
            "snapshot_id", "payload_sha256", "source_url",
            "participation_confirmation",
        }
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Roster history is missing fields: " + ", ".join(missing))
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def normalize_roster_player_observations(
    history_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    history = _read_history(history_csv)
    output: list[dict[str, Any]] = []
    seen_observations: set[tuple[str, str, str, str]] = set()
    empty_observations = missing_observations = populated_observations = 0

    for number, row in enumerate(history, start=2):
        required_values = (
            "captured_at_utc", "game_id", "game_date", "event_start_utc",
            "team_abbrev", "opponent_abbrev", "snapshot_id",
            "payload_sha256", "source_url",
        )
        if any(not row.get(field) for field in required_values):
            raise ValueError(f"Roster history row {number}: missing observation identity or provenance.")
        if len(row["payload_sha256"]) != 64:
            raise ValueError(f"Roster history row {number}: invalid payload SHA-256.")
        if not row["source_url"].startswith("https://"):
            raise ValueError(f"Roster history row {number}: source URL must use HTTPS.")
        if row["participation_confirmation"] != "NOT_ESTABLISHED":
            raise ValueError(f"Roster history row {number}: participation must remain NOT_ESTABLISHED.")
        observation_key = (
            row["snapshot_id"], row["game_id"], row["captured_at_utc"], row["team_abbrev"]
        )
        if observation_key in seen_observations:
            raise ValueError(f"Roster history row {number}: duplicate team observation.")
        seen_observations.add(observation_key)

        status = row["roster_spots_status"]
        if status == "NOT_YET_AVAILABLE":
            missing_observations += 1
            if row["listed_player_ids_json"] or row["listed_player_details_json"]:
                raise ValueError(f"Roster history row {number}: missing roster field cannot contain player data.")
            continue
        if status != "AVAILABLE":
            raise ValueError(f"Roster history row {number}: unsupported roster status {status!r}.")
        try:
            player_ids = json.loads(row["listed_player_ids_json"])
            details = json.loads(row["listed_player_details_json"])
        except json.JSONDecodeError as exc:
            raise ValueError(f"Roster history row {number}: malformed roster JSON.") from exc
        if not isinstance(player_ids, list) or not isinstance(details, list):
            raise ValueError(f"Roster history row {number}: roster IDs and details must be arrays.")
        if any(isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 for pid in player_ids):
            raise ValueError(f"Roster history row {number}: player IDs must be positive integers.")
        if len(player_ids) != len(set(player_ids)):
            raise ValueError(f"Roster history row {number}: duplicate player IDs.")
        detail_ids: list[int] = []
        for detail in details:
            if not isinstance(detail, dict):
                raise ValueError(f"Roster history row {number}: player detail must be an object.")
            pid = detail.get("player_id")
            team_id = detail.get("team_id")
            position = detail.get("position_code")
            if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
                raise ValueError(f"Roster history row {number}: invalid detail player ID.")
            if isinstance(team_id, bool) or not isinstance(team_id, int) or team_id <= 0:
                raise ValueError(f"Roster history row {number}: invalid detail team ID.")
            if position not in {"C", "L", "R", "D", "G"}:
                raise ValueError(f"Roster history row {number}: invalid detail position code.")
            detail_ids.append(pid)
        if len(detail_ids) != len(set(detail_ids)) or set(detail_ids) != set(player_ids):
            raise ValueError(f"Roster history row {number}: detail IDs must exactly match listed player IDs.")
        if not details:
            empty_observations += 1
            continue
        populated_observations += 1

        for detail in sorted(details, key=lambda item: item["player_id"]):
            position = detail["position_code"]
            output.append({
                "captured_at_utc": row["captured_at_utc"],
                "game_id": row["game_id"],
                "game_date": row["game_date"],
                "event_start_utc": row["event_start_utc"],
                "team_abbrev": row["team_abbrev"],
                "opponent_abbrev": row["opponent_abbrev"],
                "player_id": detail["player_id"],
                "player_name": detail.get("player_name", ""),
                "roster_team_id": detail["team_id"],
                "position_code": position,
                "position_group": "goalies" if position == "G" else "skaters",
                "sweater_number": detail.get("sweater_number", ""),
                "roster_spots_status": status,
                "snapshot_id": row["snapshot_id"],
                "payload_sha256": row["payload_sha256"],
                "source_url": row["source_url"],
                "participation_confirmation": "NOT_ESTABLISHED",
            })

    output_path = Path(output_csv)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)

    report = {
        "input_team_observation_rows": len(history),
        "unique_team_observations": len(seen_observations),
        "roster_field_missing_observations": missing_observations,
        "explicit_empty_roster_observations": empty_observations,
        "nonempty_roster_observations": populated_observations,
        "normalized_player_observation_rows": len(output),
        "unique_game_player_team_keys": len({
            (row["game_id"], row["player_id"], row["team_abbrev"]) for row in output
        }),
        "status": "ROSTER_PLAYER_OBSERVATIONS_NORMALIZED" if output else "NO_PLAYER_ROSTER_OBSERVATIONS",
        "betting_status": "NO_BET",
        "limitations": [
            "Each row records a player listed by the NHL rosterSpots source in one captured observation.",
            "A source-listed roster observation does not prove that the player dressed, participated, or started in goal.",
            "Repeated observations intentionally create repeated player rows; snapshot timestamp and ID distinguish them.",
            "Missing rosterSpots fields and explicit empty arrays remain separate counts and do not create player rows.",
            "Source names and sweater numbers are preserved as observed and are not independently authenticated.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize player-level NHL rosterSpots observations.")
    parser.add_argument("--input", default="data/processed/roster_spot_history.csv")
    parser.add_argument("--output", default="data/processed/roster_player_observations.csv")
    parser.add_argument("--report", default="data/processed/roster_player_observations_report.json")
    args = parser.parse_args()
    report = normalize_roster_player_observations(args.input, args.output, args.report)
    print("NHL roster player-observation normalization complete.")
    for key in (
        "input_team_observation_rows", "unique_team_observations",
        "roster_field_missing_observations", "explicit_empty_roster_observations",
        "nonempty_roster_observations", "normalized_player_observation_rows",
        "status", "betting_status",
    ):
        print(f"{key}: {report[key]}")
    print("Source-listed players are not automatically classified as participants or starters.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
