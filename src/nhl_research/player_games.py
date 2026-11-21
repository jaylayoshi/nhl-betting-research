"""Deterministic extraction of player-game rows from archived NHL boxscores."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path
from typing import Any

COLUMNS = [
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position", "position_group", "played",
    "goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots",
    "plus_minus", "toi", "saves", "saves_method", "shots_against",
    "save_pctg", "goals_against", "player_stats_json",
]


def _localized(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get("default"), str):
        return value["default"]
    return None


def _number(player: dict[str, Any], *keys: str) -> int | float | None:
    for key in keys:
        value = player.get(key)
        if not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value):
            return value
    return None


def _player_name(player: dict[str, Any]) -> str | None:
    name = _localized(player.get("name"))
    if name:
        return name
    first, last = _localized(player.get("firstName")), _localized(player.get("lastName"))
    return " ".join(part for part in (first, last) if part) or None


def _toi_seconds(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(\d{1,3}):(\d{2})", value)
    if not match:
        match = re.fullmatch(r"(\d+):(\d{2}):(\d{2})", value)
        if not match:
            return None
        hours, minutes, seconds = map(int, match.groups())
        return hours * 3600 + minutes * 60 + seconds
    minutes, seconds = map(int, match.groups())
    return minutes * 60 + seconds


def _played(player: dict[str, Any], toi: Any) -> bool:
    seconds = _toi_seconds(toi)
    shifts = _number(player, "shifts")
    return (seconds is not None and seconds > 0) or (shifts is not None and shifts > 0)


def _rows_from_document(document: dict[str, Any], source_path: Path) -> list[dict[str, Any]]:
    payload = document.get("payload")
    if not isinstance(payload, dict):
        raise ValueError(f"{source_path}: missing payload object")
    game_id, game_date = payload.get("id"), payload.get("gameDate")
    season, game_type = payload.get("season"), payload.get("gameType")
    player_stats = payload.get("playerByGameStats")
    if not isinstance(game_id, int) or isinstance(game_id, bool):
        raise ValueError(f"{source_path}: invalid game id")
    if not isinstance(game_date, str) or not isinstance(season, int) or not isinstance(game_type, int):
        raise ValueError(f"{source_path}: missing game date, season, or game type")
    if not isinstance(player_stats, dict):
        raise ValueError(f"{source_path}: missing playerByGameStats")

    rows, seen = [], set()
    for side in ("homeTeam", "awayTeam"):
        groups, team = player_stats.get(side), payload.get(side)
        if not isinstance(groups, dict) or not isinstance(team, dict):
            raise ValueError(f"{source_path}: malformed {side} player/team data")
        abbrev = team.get("abbrev")
        if not isinstance(abbrev, str):
            raise ValueError(f"{source_path}: {side} is missing team abbreviation")
        for group in ("forwards", "defense", "goalies"):
            players = groups.get(group)
            if not isinstance(players, list):
                raise ValueError(f"{source_path}: {side}.{group} must be an array")
            for player in players:
                if not isinstance(player, dict):
                    raise ValueError(f"{source_path}: player entry is not an object")
                pid = player.get("playerId")
                if not isinstance(pid, int) or isinstance(pid, bool):
                    raise ValueError(f"{source_path}: player is missing integer playerId")
                key = (side, pid)
                if key in seen:
                    raise ValueError(f"{source_path}: duplicate player {pid} for {side}")
                seen.add(key)

                toi = player.get("toi", player.get("timeOnIce"))
                played = _played(player, toi)
                shots_against = _number(player, "shotsAgainst") if group == "goalies" else None
                goals_against = _number(player, "goalsAgainst") if group == "goalies" else None
                source_saves = _number(player, "saves") if group == "goalies" else None
                saves = source_saves
                if group != "goalies" or not played:
                    saves_method = "not_applicable"
                    saves = None
                elif source_saves is not None:
                    saves_method = "source"
                elif shots_against is not None and goals_against is not None:
                    saves = shots_against - goals_against
                    saves_method = "derived"
                else:
                    saves_method = "missing"

                rows.append({
                    "game_id": game_id, "game_date": game_date, "season": season, "game_type": game_type,
                    "team_side": "home" if side == "homeTeam" else "away", "team_abbrev": abbrev,
                    "player_id": pid, "player_name": _player_name(player), "position": player.get("position"),
                    "position_group": group, "played": played,
                    "goals": _number(player, "goals"), "assists": _number(player, "assists"),
                    "points": _number(player, "points"), "shots_on_goal": _number(player, "sog", "shots"),
                    "hits": _number(player, "hits"), "blocked_shots": _number(player, "blockedShots"),
                    "plus_minus": _number(player, "plusMinus"), "toi": toi,
                    "saves": saves, "saves_method": saves_method, "shots_against": shots_against,
                    "save_pctg": _number(player, "savePctg") if group == "goalies" else None,
                    "goals_against": goals_against,
                    "player_stats_json": json.dumps(player, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
                })
    return rows


def export_player_games(archive_dir: str | Path, output_path: str | Path) -> dict[str, int]:
    root = Path(archive_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Archive directory not found: {root}")
    files = sorted(root.rglob("*.json"))
    rows, games = [], {}
    non_boxscore_skipped = 0
    boxscore_files = 0
    boxscores_without_player_stats_skipped = 0
    for path in files:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read archive file {path}: {exc}") from exc
        if not isinstance(document, dict):
            raise ValueError(f"{path}: archive document must be an object")
        source_url = document.get("source_url")
        if not isinstance(source_url, str):
            raise ValueError(f"{path}: archive document is missing source_url")
        if not re.search(r"/gamecenter/\d+/boxscore(?:$|[?#])", source_url):
            non_boxscore_skipped += 1
            continue
        boxscore_files += 1
        payload = document.get("payload")
        if isinstance(payload, dict) and "playerByGameStats" not in payload:
            # Pregame/in-progress gamecenter observations are valid raw evidence,
            # but they are not historical player-game stat records.
            boxscores_without_player_stats_skipped += 1
            continue
        extracted = _rows_from_document(document, path)
        ids = {row["game_id"] for row in extracted}
        if len(ids) != 1:
            raise ValueError(f"{path}: expected rows from exactly one game")
        gid = next(iter(ids))
        if gid in games:
            if games[gid] != extracted:
                raise ValueError(f"Conflicting archived boxscore versions for game {gid}")
            continue
        games[gid] = extracted
        rows.extend(extracted)

    rows.sort(key=lambda r: (r["game_date"], r["game_id"], r["team_side"], r["player_id"]))
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)
    return {
        "archive_files_scanned": len(files),
        "boxscore_snapshots_processed": boxscore_files,
        "boxscore_snapshots_without_player_stats_skipped": boxscores_without_player_stats_skipped,
        "non_boxscore_snapshots_skipped": non_boxscore_skipped,
        "unique_games_exported": len(games),
        "player_game_rows_exported": len(rows),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export player-game rows from archived NHL boxscores.")
    parser.add_argument("--archive-dir", default="archive/raw")
    parser.add_argument("--output", default="data/processed/player_games.csv")
    args = parser.parse_args()
    result = export_player_games(args.archive_dir, args.output)
    print("Player-game export complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Snapshots without playerByGameStats are retained in the raw archive but excluded from historical player-game rows.")
    print("Historical player-game rows are post-game observations, not historical pregame snapshots.")
    print(f"Output: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
