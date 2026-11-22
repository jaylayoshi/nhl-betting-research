"""Capture current NHL club rosters for exact identity resolution only.

The NHL web API roster endpoint is used as a secondary identity source. A current
club roster is not a game-day lineup and never establishes dressing, availability,
or a starting goalie. Output is staging-only and cannot promote evidence.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

API_ROOT = "https://api-web.nhle.com/v1"
FIELDS = (
    "captured_at_utc", "game_id", "event_start_utc", "game_date",
    "team_abbrev", "player_id", "player_name", "position_code",
    "position_group", "source_url", "source_record_id",
)


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError("Timestamp must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _default_text(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("default", "")
    return str(value or "").strip()


def _read_schedule(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {
            "event_start_utc", "game_date", "game_id", "game_state",
            "schedule_state", "home_team_abbrev", "away_team_abbrev",
        }
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Schedule is missing fields: " + ", ".join(missing))
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def _validate_roster_payload(payload: Any, team: str) -> list[dict[str, str]]:
    if not isinstance(payload, dict):
        raise ValueError("ROSTER_RESPONSE_NOT_OBJECT")
    output: list[dict[str, str]] = []
    groups = (("forwards", "F"), ("defensemen", "D"), ("goalies", "G"))
    if not all(isinstance(payload.get(key), list) for key, _ in groups):
        raise ValueError("ROSTER_RESPONSE_MISSING_EXPECTED_GROUPS")
    for group, fallback_position in groups:
        for player in payload[group]:
            if not isinstance(player, dict):
                raise ValueError("ROSTER_PLAYER_NOT_OBJECT")
            player_id = player.get("id")
            first = _default_text(player.get("firstName"))
            last = _default_text(player.get("lastName"))
            name = " ".join(part for part in (first, last) if part).strip()
            position = str(player.get("positionCode") or fallback_position).strip().upper()
            if not isinstance(player_id, int) or player_id <= 0 or not name:
                raise ValueError("ROSTER_PLAYER_ID_OR_NAME_INVALID")
            if position not in {"C", "L", "R", "F", "D", "G"}:
                raise ValueError("ROSTER_PLAYER_POSITION_INVALID")
            output.append({
                "team_abbrev": team,
                "player_id": str(player_id),
                "player_name": name,
                "position_code": position,
                "position_group": "goalies" if position == "G" else "skaters",
            })
    return output


def capture_official_team_rosters(
    schedule_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
    captured_at_utc: str | None = None,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    captured = captured_at_utc or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    captured_dt = _utc(captured)
    schedule = _read_schedule(schedule_csv)
    future_games = [
        row for row in schedule
        if row["game_state"].upper() == "FUT"
        and row["schedule_state"].upper() == "OK"
        and _utc(row["event_start_utc"]) > captured_dt
    ]
    teams = sorted({
        team for game in future_games
        for team in (game["home_team_abbrev"], game["away_team_abbrev"])
        if re.fullmatch(r"[A-Z]{2,3}", team)
    })
    client = session or requests.Session()
    roster_by_team: dict[str, list[dict[str, str]]] = {}
    failures: list[dict[str, str]] = []
    for team in teams:
        url = f"{API_ROOT}/roster/{team}/current"
        try:
            response = client.get(
                url, timeout=25,
                headers={"User-Agent": "nhl-betting-research/0.1 (+research)"},
            )
            response.raise_for_status()
            if not (response.url.startswith("https://api-web.nhle.com/") and
                    "application/json" in response.headers.get("Content-Type", "").casefold()):
                raise ValueError("ROSTER_RESPONSE_SOURCE_OR_CONTENT_TYPE_INVALID")
            roster_by_team[team] = _validate_roster_payload(response.json(), team)
        except (requests.RequestException, ValueError) as exc:
            failures.append({"team_abbrev": team, "source_url": url, "reason": str(exc)[:300]})

    rows: list[dict[str, str]] = []
    for game in future_games:
        for team in (game["home_team_abbrev"], game["away_team_abbrev"]):
            for player in roster_by_team.get(team, []):
                source_url = f"{API_ROOT}/roster/{team}/current"
                digest = hashlib.sha256(
                    f"{captured}|{game['game_id']}|{team}|{player['player_id']}|{source_url}".encode()
                ).hexdigest()
                rows.append({
                    "captured_at_utc": captured,
                    "game_id": game["game_id"],
                    "event_start_utc": game["event_start_utc"],
                    "game_date": game["game_date"],
                    **player,
                    "source_url": source_url,
                    "source_record_id": digest,
                })

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    report = {
        "captured_at_utc": captured,
        "future_games_considered": len(future_games),
        "teams_requested": len(teams),
        "teams_with_roster_data": len(roster_by_team),
        "teams_with_failures": len(failures),
        "roster_player_rows": len(rows),
        "unique_team_player_ids": len({
            (row["team_abbrev"], row["player_id"]) for row in rows
        }),
        "failures": failures,
        "identity_source_only": True,
        "participation_confirmations": 0,
        "goalie_start_confirmations": 0,
        "permanent_ledger_modified": False,
        "betting_status": "NO_BET",
        "status": "TEAM_ROSTERS_CAPTURED" if rows else "NO_TEAM_ROSTERS_CAPTURED",
        "limitations": [
            "Current team roster is used only to resolve exact player identity and position.",
            "Roster membership does not establish game-day availability, dressing, participation, or a goalie start.",
            "Rows are scoped to an exact scheduled game and team; identity resolver still requires exact full-name match.",
            "No fuzzy matching, inferred call-up, player status, or evidence promotion is performed.",
            "A team-level request failure is retained in the report; missing data remains unresolved.",
            "The NHL web API endpoint is public but not formally documented by the NHL; response shape is validated fail-closed.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture NHL club rosters for identity resolution only.")
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--output", default="data/processed/official_team_roster_players.csv")
    parser.add_argument("--report", default="data/processed/official_team_roster_report.json")
    args = parser.parse_args()
    report = capture_official_team_rosters(args.schedule, args.output, args.report)
    for key in ("future_games_considered", "teams_requested", "teams_with_roster_data",
                "teams_with_failures", "roster_player_rows", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Roster membership is identity-only; no participation or goalie-start claims were created.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
