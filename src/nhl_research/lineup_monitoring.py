"""Audit repeated, immutable NHL gamecenter observations for upcoming games.

Player IDs appearing in a gamecenter response are source-listed only. This
module tracks when the endpoint first exposes player statistics and how its
listed player sets change; it never infers dressed status or a starting goalie.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HISTORY_FIELDS = (
    "captured_at_utc", "game_id", "game_date", "event_start_utc",
    "team_abbrev", "opponent_abbrev", "player_stats_status",
    "listed_forward_count", "listed_defense_count", "listed_goalie_count",
    "listed_player_count", "listed_forward_ids_json", "listed_defense_ids_json",
    "listed_goalie_ids_json", "added_player_ids_json", "removed_player_ids_json",
    "lineup_change_detected", "participation_confirmation", "snapshot_id",
    "payload_sha256", "source_url",
)
SUMMARY_FIELDS = (
    "game_id", "game_date", "event_start_utc", "home_team_abbrev",
    "away_team_abbrev", "gamecenter_snapshot_count",
    "player_stats_available_snapshot_count", "player_stats_unavailable_snapshot_count",
    "first_player_stats_available_at_utc", "latest_capture_at_utc",
    "latest_player_stats_status", "team_player_list_change_count",
)


def _utc(value: str, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty UTC timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _schedule(path: str | Path, now: datetime) -> dict[str, dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"game_id", "game_date", "event_start_utc", "game_state",
                    "schedule_state", "home_team_abbrev", "away_team_abbrev"}
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Schedule is missing fields: " + ", ".join(missing))
        games: dict[str, dict[str, str]] = {}
        for number, row in enumerate(reader, start=2):
            game_id = (row.get("game_id") or "").strip()
            if not game_id or game_id in games:
                raise ValueError(f"Schedule row {number}: missing or duplicate game_id.")
            start = _utc((row.get("event_start_utc") or "").strip(), "event_start_utc")
            if ((row.get("game_state") or "").upper() == "FUT"
                    and (row.get("schedule_state") or "").upper() == "OK"
                    and start > now):
                games[game_id] = {key: (row.get(key) or "").strip() for key in required}
    return games


def _player_ids(stats: Any, side: str, role: str, snapshot_id: Any) -> list[int]:
    team_stats = stats.get(side) if isinstance(stats, dict) else None
    if not isinstance(team_stats, dict):
        raise ValueError(f"Snapshot {snapshot_id}: missing {side} player statistics.")
    players = team_stats.get(role)
    if not isinstance(players, list):
        raise ValueError(f"Snapshot {snapshot_id}: {side}.{role} must be an array.")
    ids: list[int] = []
    for player in players:
        if not isinstance(player, dict):
            raise ValueError(f"Snapshot {snapshot_id}: invalid player entry.")
        player_id = player.get("playerId")
        if isinstance(player_id, bool) or not isinstance(player_id, int) or player_id <= 0:
            raise ValueError(f"Snapshot {snapshot_id}: invalid playerId.")
        ids.append(player_id)
    if len(ids) != len(set(ids)):
        raise ValueError(f"Snapshot {snapshot_id}: duplicate player IDs in {side}.{role}.")
    return sorted(ids)


def audit_lineup_history(
    archive_dir: str | Path,
    schedule_csv: str | Path,
    history_csv: str | Path,
    summary_csv: str | Path,
    report_json: str | Path,
    *,
    now_utc: datetime | None = None,
    lookback_days: int = 3,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None or now.utcoffset().total_seconds() != 0:
        raise ValueError("now_utc must be timezone-aware UTC.")
    now = now.astimezone(timezone.utc)
    if isinstance(lookback_days, bool) or not isinstance(lookback_days, int) or lookback_days <= 0:
        raise ValueError("lookback_days must be a positive integer.")
    cutoff_date = now.date() - timedelta(days=lookback_days)
    games = _schedule(schedule_csv, now)
    snapshots: dict[str, list[dict[str, Any]]] = {game_id: [] for game_id in games}

    archive_root = Path(archive_dir)
    for path in sorted(archive_root.rglob("*.json")):
        try:
            relative = path.relative_to(archive_root)
            if len(relative.parts) >= 4:
                archive_date = datetime.strptime("/".join(relative.parts[:3]), "%Y/%m/%d").date()
                if archive_date < cutoff_date:
                    continue
        except ValueError as exc:
            raise ValueError(f"Unexpected raw archive date folder: {path}") from exc
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read raw archive snapshot {path}: {exc}") from exc
        if not isinstance(document, dict):
            raise ValueError(f"Raw archive snapshot must be an object: {path}")
        url = document.get("source_url", "")
        if "/gamecenter/" not in url or not url.endswith("/boxscore"):
            continue
        event_id = str(document.get("event_id") or "")
        if event_id not in games:
            continue
        required = ("snapshot_id", "retrieved_at", "payload_sha256", "payload")
        if any(key not in document for key in required):
            raise ValueError(f"Gamecenter archive snapshot missing metadata: {path}")
        if document.get("validation_status") != "VALID" or len(str(document["payload_sha256"])) != 64:
            raise ValueError(f"Gamecenter archive snapshot failed metadata validation: {path}")
        captured = _utc(document["retrieved_at"], "retrieved_at")
        game = games[event_id]
        payload = document["payload"]
        if not isinstance(payload, dict) or payload.get("id") != int(event_id):
            raise ValueError(f"Gamecenter snapshot {document['snapshot_id']}: game ID mismatch.")
        if payload.get("gameDate") != game["game_date"]:
            raise ValueError(f"Gamecenter snapshot {document['snapshot_id']}: game date mismatch.")
        home, away = payload.get("homeTeam"), payload.get("awayTeam")
        if (not isinstance(home, dict) or not isinstance(away, dict)
                or str(home.get("abbrev", "")).upper() != game["home_team_abbrev"].upper()
                or str(away.get("abbrev", "")).upper() != game["away_team_abbrev"].upper()):
            raise ValueError(f"Gamecenter snapshot {document['snapshot_id']}: team identity mismatch.")
        snapshots[event_id].append({
            "snapshot_id": document["snapshot_id"],
            "captured_at_utc": captured.isoformat().replace("+00:00", "Z"),
            "payload_sha256": document["payload_sha256"],
            "source_url": url,
            "payload": payload,
        })

    history_rows: list[dict[str, Any]] = []
    summary_rows: list[dict[str, Any]] = []
    games_with_stats = 0
    games_without_stats = 0
    total_changes = 0

    for game_id, game in sorted(games.items(), key=lambda item: (_utc(item[1]["event_start_utc"], "event_start_utc"), item[0])):
        observations = sorted(snapshots[game_id], key=lambda item: (item["captured_at_utc"], int(item["snapshot_id"])))
        previous: dict[str, dict[str, set[int]]] = {}
        first_stats_at = ""
        available_count = 0
        unavailable_count = 0
        game_changes = 0
        for observation in observations:
            payload = observation["payload"]
            stats = payload.get("playerByGameStats")
            stats_available = isinstance(stats, dict)
            if stats_available:
                available_count += 1
                if not first_stats_at:
                    first_stats_at = observation["captured_at_utc"]
            else:
                unavailable_count += 1
            for team, opponent, side in (
                (game["home_team_abbrev"], game["away_team_abbrev"], "homeTeam"),
                (game["away_team_abbrev"], game["home_team_abbrev"], "awayTeam"),
            ):
                if not stats_available:
                    role_ids = {"forwards": [], "defense": [], "goalies": []}
                    counts: dict[str, Any] = {"listed_forward_count": "", "listed_defense_count": "",
                                              "listed_goalie_count": "", "listed_player_count": ""}
                    added: list[int] = []
                    removed: list[int] = []
                    changed: Any = ""
                    status = "NOT_YET_AVAILABLE"
                    ids_json = {"listed_forward_ids_json": "", "listed_defense_ids_json": "",
                                "listed_goalie_ids_json": ""}
                else:
                    role_ids = {role: _player_ids(stats, side, role, observation["snapshot_id"])
                                for role in ("forwards", "defense", "goalies")}
                    current = {role: set(ids) for role, ids in role_ids.items()}
                    old = previous.get(team)
                    added = sorted(set().union(*(current[r] - old[r] for r in current))) if old else []
                    removed = sorted(set().union(*(old[r] - current[r] for r in current))) if old else []
                    changed = bool(added or removed) if old else False
                    game_changes += int(changed)
                    counts = {
                        "listed_forward_count": len(role_ids["forwards"]),
                        "listed_defense_count": len(role_ids["defense"]),
                        "listed_goalie_count": len(role_ids["goalies"]),
                        "listed_player_count": sum(len(values) for values in role_ids.values()),
                    }
                    ids_json = {
                        "listed_forward_ids_json": json.dumps(role_ids["forwards"]),
                        "listed_defense_ids_json": json.dumps(role_ids["defense"]),
                        "listed_goalie_ids_json": json.dumps(role_ids["goalies"]),
                    }
                    previous[team] = current
                    status = "AVAILABLE"
                history_rows.append({
                    "captured_at_utc": observation["captured_at_utc"],
                    "game_id": game_id, "game_date": game["game_date"],
                    "event_start_utc": game["event_start_utc"], "team_abbrev": team,
                    "opponent_abbrev": opponent, "player_stats_status": status,
                    **counts, **ids_json,
                    "added_player_ids_json": json.dumps(added) if stats_available else "",
                    "removed_player_ids_json": json.dumps(removed) if stats_available else "",
                    "lineup_change_detected": changed,
                    "participation_confirmation": "NOT_ESTABLISHED",
                    "snapshot_id": observation["snapshot_id"],
                    "payload_sha256": observation["payload_sha256"],
                    "source_url": observation["source_url"],
                })
        if available_count:
            games_with_stats += 1
        elif observations:
            games_without_stats += 1
        total_changes += game_changes
        summary_rows.append({
            "game_id": game_id, "game_date": game["game_date"],
            "event_start_utc": game["event_start_utc"],
            "home_team_abbrev": game["home_team_abbrev"],
            "away_team_abbrev": game["away_team_abbrev"],
            "gamecenter_snapshot_count": len(observations),
            "player_stats_available_snapshot_count": available_count,
            "player_stats_unavailable_snapshot_count": unavailable_count,
            "first_player_stats_available_at_utc": first_stats_at,
            "latest_capture_at_utc": observations[-1]["captured_at_utc"] if observations else "",
            "latest_player_stats_status": (
                "AVAILABLE" if observations and isinstance(observations[-1]["payload"].get("playerByGameStats"), dict)
                else "NOT_YET_AVAILABLE" if observations else "NO_CAPTURE"
            ),
            "team_player_list_change_count": game_changes,
        })

    for path, fields, rows in (
        (history_csv, HISTORY_FIELDS, history_rows),
        (summary_csv, SUMMARY_FIELDS, summary_rows),
    ):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    report = {
        "archive_lookback_days": lookback_days,
        "archive_scan_cutoff_date": cutoff_date.isoformat(),
        "upcoming_games_in_schedule": len(games),
        "games_with_gamecenter_history": sum(bool(snapshots[g]) for g in games),
        "games_with_player_stats_available": games_with_stats,
        "games_with_captures_but_no_player_stats": games_without_stats,
        "gamecenter_snapshot_count": sum(len(items) for items in snapshots.values()),
        "team_observation_rows": len(history_rows),
        "team_player_list_change_count": total_changes,
        "status": "LINEUP_HISTORY_AUDITED" if history_rows else "NO_GAMECENTER_HISTORY",
        "betting_status": "NO_BET",
        "limitations": [
            "A gamecenter player list is a source observation, not proof that a player dressed or will dress.",
            "A goalie appearing in a goalie list is not proof that the goalie is the announced starter.",
            "Added/removed IDs describe changes in the source response only; they do not label scratches or participation.",
            "The first observed availability time is bounded by capture cadence and is not the exact NHL publication time.",
            "Only immutable archived snapshots are analyzed; missing captures are not imputed.",
        ],
    }
    target = Path(report_json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit repeated NHL gamecenter lineup observations.")
    parser.add_argument("--archive-dir", default="archive/raw")
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--history-output", default="data/processed/lineup_monitoring_history.csv")
    parser.add_argument("--summary-output", default="data/processed/lineup_monitoring_summary.csv")
    parser.add_argument("--report", default="data/processed/lineup_monitoring_report.json")
    parser.add_argument("--lookback-days", type=int, default=3)
    args = parser.parse_args()
    report = audit_lineup_history(args.archive_dir, args.schedule, args.history_output,
                                  args.summary_output, args.report, lookback_days=args.lookback_days)
    print("NHL repeated lineup monitoring audit complete.")
    for key in ("upcoming_games_in_schedule", "games_with_gamecenter_history",
                "games_with_player_stats_available", "games_with_captures_but_no_player_stats",
                "gamecenter_snapshot_count", "team_observation_rows",
                "team_player_list_change_count", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Listed-player changes are observations only; participation is not confirmed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
