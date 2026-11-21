"""Audit repeated play-by-play rosterSpots observations from immutable raw snapshots.

Roster-spot membership is source-listed only. It is not proof of participation
or starting-goalie status.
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
    "team_abbrev", "opponent_abbrev", "roster_spots_status",
    "listed_player_count", "listed_goalie_count", "listed_player_ids_json", "listed_player_details_json",
    "added_player_ids_json", "removed_player_ids_json",
    "source_list_change_detected", "participation_confirmation",
    "snapshot_id", "payload_sha256", "source_url",
)
SUMMARY_FIELDS = (
    "game_id", "game_date", "event_start_utc", "home_team_abbrev",
    "away_team_abbrev", "play_by_play_snapshot_count",
    "roster_spots_available_snapshot_count",
    "roster_spots_missing_snapshot_count",
    "nonempty_roster_spots_snapshot_count",
    "first_roster_spots_available_at_utc",
    "first_nonempty_roster_spots_at_utc", "latest_capture_at_utc",
    "latest_roster_spots_status", "team_source_list_change_count",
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


def audit_roster_spot_history(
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
    cutoff = now.date() - timedelta(days=lookback_days)

    with Path(schedule_csv).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"game_id", "game_date", "event_start_utc", "game_state",
                    "schedule_state", "home_team_id", "away_team_id",
                    "home_team_abbrev", "away_team_abbrev"}
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Schedule is missing fields: " + ", ".join(missing))
        games: dict[str, dict[str, str]] = {}
        for number, row in enumerate(reader, start=2):
            game_id = (row.get("game_id") or "").strip()
            if not game_id or game_id in games:
                raise ValueError(f"Schedule row {number}: missing or duplicate game_id.")
            start = _utc(row["event_start_utc"], "event_start_utc")
            if (row["game_state"].upper() == "FUT" and row["schedule_state"].upper() == "OK" and start > now):
                games[game_id] = {k: (row.get(k) or "").strip() for k in required}

    snapshots: dict[str, list[dict[str, Any]]] = {game_id: [] for game_id in games}
    root = Path(archive_dir)
    for path in sorted(root.rglob("*.json")):
        relative = path.relative_to(root)
        if len(relative.parts) >= 4:
            try:
                archive_date = datetime.strptime("/".join(relative.parts[:3]), "%Y/%m/%d").date()
            except ValueError as exc:
                raise ValueError(f"Unexpected raw archive date folder: {path}") from exc
            if archive_date < cutoff:
                continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read raw archive snapshot {path}: {exc}") from exc
        if not isinstance(document, dict):
            raise ValueError(f"Raw archive snapshot must be an object: {path}")
        url = document.get("source_url", "")
        if "/gamecenter/" not in url or not url.endswith("/play-by-play"):
            continue
        game_id = str(document.get("event_id") or "")
        if game_id not in games:
            continue
        required_meta = ("snapshot_id", "retrieved_at", "payload_sha256", "payload")
        if any(k not in document for k in required_meta):
            raise ValueError(f"Play-by-play snapshot missing metadata: {path}")
        if document.get("validation_status") != "VALID" or len(str(document["payload_sha256"])) != 64:
            raise ValueError(f"Play-by-play snapshot failed metadata validation: {path}")
        captured = _utc(document["retrieved_at"], "retrieved_at")
        game = games[game_id]
        payload = document["payload"]
        if not isinstance(payload, dict) or payload.get("id") != int(game_id):
            raise ValueError(f"Play-by-play snapshot {document['snapshot_id']}: game ID mismatch.")
        if payload.get("gameDate") != game["game_date"]:
            raise ValueError(f"Play-by-play snapshot {document['snapshot_id']}: game date mismatch.")
        for key, expected_id, expected_abbrev in (
            ("homeTeam", int(game["home_team_id"]), game["home_team_abbrev"]),
            ("awayTeam", int(game["away_team_id"]), game["away_team_abbrev"]),
        ):
            team = payload.get(key)
            if not isinstance(team, dict) or team.get("id") != expected_id or team.get("abbrev") != expected_abbrev:
                raise ValueError(f"Play-by-play snapshot {document['snapshot_id']}: {key} identity mismatch.")
        if "rosterSpots" in payload and not isinstance(payload["rosterSpots"], list):
            raise ValueError(f"Play-by-play snapshot {document['snapshot_id']}: rosterSpots must be an array.")
        snapshots[game_id].append({
            "snapshot_id": document["snapshot_id"],
            "captured_at_utc": captured.isoformat().replace("+00:00", "Z"),
            "payload_sha256": document["payload_sha256"],
            "source_url": url, "payload": payload,
        })

    history: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    total_changes = available_games = populated_games = 0
    for game_id, game in sorted(games.items(), key=lambda x: (_utc(x[1]["event_start_utc"], "event_start_utc"), x[0])):
        observations = sorted(snapshots[game_id], key=lambda x: (x["captured_at_utc"], int(x["snapshot_id"])))
        previous: dict[str, set[int]] = {}
        first_available = first_nonempty = ""
        available_count = missing_count = nonempty_count = changes = 0
        for obs in observations:
            payload = obs["payload"]
            present = "rosterSpots" in payload
            spots = payload.get("rosterSpots", []) if present else []
            if present:
                available_count += 1
                if not first_available:
                    first_available = obs["captured_at_utc"]
                if spots:
                    nonempty_count += 1
                    if not first_nonempty:
                        first_nonempty = obs["captured_at_utc"]
            else:
                missing_count += 1
            by_team: dict[str, list[dict[str, Any]]] = {
                game["home_team_abbrev"]: [], game["away_team_abbrev"]: []
            }
            seen_ids: set[int] = set()
            for index, spot in enumerate(spots):
                if not isinstance(spot, dict):
                    raise ValueError(f"Snapshot {obs['snapshot_id']}: roster spot {index} is not an object.")
                pid, tid, pos = spot.get("playerId"), spot.get("teamId"), spot.get("positionCode")
                if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid in seen_ids:
                    raise ValueError(f"Snapshot {obs['snapshot_id']}: invalid or duplicate playerId.")
                seen_ids.add(pid)
                if tid == int(game["home_team_id"]):
                    team_abbrev = game["home_team_abbrev"]
                elif tid == int(game["away_team_id"]):
                    team_abbrev = game["away_team_abbrev"]
                else:
                    raise ValueError(f"Snapshot {obs['snapshot_id']}: roster spot teamId is not in scheduled game.")
                if pos not in {"C", "L", "R", "D", "G"}:
                    raise ValueError(f"Snapshot {obs['snapshot_id']}: invalid positionCode.")
                by_team[team_abbrev].append(spot)
            for team, opponent in (
                (game["home_team_abbrev"], game["away_team_abbrev"]),
                (game["away_team_abbrev"], game["home_team_abbrev"]),
            ):
                current = {p["playerId"] for p in by_team[team]}
                details = []
                for player in sorted(by_team[team], key=lambda item: item["playerId"]):
                    def name_part(value):
                        if not isinstance(value, dict):
                            return ""
                        return str(value.get("default") or next(iter(value.values()), ""))
                    details.append({
                        "player_id": player["playerId"],
                        "player_name": " ".join(part for part in (
                            name_part(player.get("firstName")), name_part(player.get("lastName"))
                        ) if part),
                        "team_id": player["teamId"],
                        "position_code": player["positionCode"],
                        "sweater_number": player.get("sweaterNumber", ""),
                    })
                old = previous.get(team)
                added = sorted(current - old) if old is not None and present else []
                removed = sorted(old - current) if old is not None and present else []
                changed = bool(added or removed) if old is not None and present else ""
                if present:
                    previous[team] = current
                    changes += int(bool(changed))
                history.append({
                    "captured_at_utc": obs["captured_at_utc"], "game_id": game_id,
                    "game_date": game["game_date"], "event_start_utc": game["event_start_utc"],
                    "team_abbrev": team, "opponent_abbrev": opponent,
                    "roster_spots_status": "AVAILABLE" if present else "NOT_YET_AVAILABLE",
                    "listed_player_count": len(by_team[team]) if present else "",
                    "listed_goalie_count": sum(p["positionCode"] == "G" for p in by_team[team]) if present else "",
                    "listed_player_ids_json": json.dumps(sorted(current)) if present else "",
                    "listed_player_details_json": json.dumps(details, sort_keys=True) if present else "",
                    "added_player_ids_json": json.dumps(added) if present else "",
                    "removed_player_ids_json": json.dumps(removed) if present else "",
                    "source_list_change_detected": changed,
                    "participation_confirmation": "NOT_ESTABLISHED",
                    "snapshot_id": obs["snapshot_id"], "payload_sha256": obs["payload_sha256"],
                    "source_url": obs["source_url"],
                })
        if available_count:
            available_games += 1
        if nonempty_count:
            populated_games += 1
        total_changes += changes
        latest = observations[-1] if observations else None
        summaries.append({
            "game_id": game_id, "game_date": game["game_date"],
            "event_start_utc": game["event_start_utc"],
            "home_team_abbrev": game["home_team_abbrev"], "away_team_abbrev": game["away_team_abbrev"],
            "play_by_play_snapshot_count": len(observations),
            "roster_spots_available_snapshot_count": available_count,
            "roster_spots_missing_snapshot_count": missing_count,
            "nonempty_roster_spots_snapshot_count": nonempty_count,
            "first_roster_spots_available_at_utc": first_available,
            "first_nonempty_roster_spots_at_utc": first_nonempty,
            "latest_capture_at_utc": latest["captured_at_utc"] if latest else "",
            "latest_roster_spots_status": (
                "AVAILABLE_NONEMPTY" if latest and latest["payload"].get("rosterSpots")
                else "AVAILABLE_EMPTY" if latest and "rosterSpots" in latest["payload"]
                else "NOT_YET_AVAILABLE" if latest else "NO_CAPTURE"
            ),
            "team_source_list_change_count": changes,
        })

    for path, fields, rows in ((history_csv, HISTORY_FIELDS, history), (summary_csv, SUMMARY_FIELDS, summaries)):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    report = {
        "archive_lookback_days": lookback_days, "archive_scan_cutoff_date": cutoff.isoformat(),
        "upcoming_games_in_schedule": len(games),
        "games_with_play_by_play_history": sum(bool(snapshots[g]) for g in games),
        "games_with_roster_spots_available": available_games,
        "games_with_nonempty_roster_spots": populated_games,
        "play_by_play_snapshot_count": sum(len(v) for v in snapshots.values()),
        "roster_spot_team_observation_rows": len(history),
        "team_source_list_change_count": total_changes,
        "status": "ROSTER_SPOT_HISTORY_AUDITED" if history else "NO_PLAY_BY_PLAY_HISTORY",
        "betting_status": "NO_BET",
        "limitations": [
            "rosterSpots is a source-listed collection, not proof of participation.",
            "Per-player names, IDs, team IDs, position codes, and sweater numbers are preserved as source observations, not participation or starter evidence.",
            "Goalie positionCode G is not a starting-goalie announcement.",
            "Added/removed IDs are source-response changes only, not scratch labels.",
            "First observed timestamps are bounded by capture cadence, not exact publication times.",
            "Missing fields and explicit empty arrays remain distinct; no missing observations are imputed.",
        ],
    }
    target = Path(report_json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit repeated NHL play-by-play rosterSpots observations.")
    parser.add_argument("--archive-dir", default="archive/raw")
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--history-output", default="data/processed/roster_spot_history.csv")
    parser.add_argument("--summary-output", default="data/processed/roster_spot_history_summary.csv")
    parser.add_argument("--report", default="data/processed/roster_spot_history_report.json")
    parser.add_argument("--lookback-days", type=int, default=3)
    args = parser.parse_args()
    report = audit_roster_spot_history(args.archive_dir, args.schedule, args.history_output,
                                       args.summary_output, args.report, lookback_days=args.lookback_days)
    print("NHL repeated roster-spot history audit complete.")
    for key in ("upcoming_games_in_schedule", "games_with_play_by_play_history",
                "games_with_roster_spots_available", "games_with_nonempty_roster_spots",
                "play_by_play_snapshot_count", "roster_spot_team_observation_rows",
                "team_source_list_change_count", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Source-list changes are not participation or scratch determinations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
