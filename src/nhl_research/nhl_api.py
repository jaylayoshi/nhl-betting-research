"""NHL public web API endpoints and conservative response validation.

The NHL web API is not treated as a versioned, guaranteed public contract.
Keep raw responses and fail closed when the response shape is unexpected.
"""

from __future__ import annotations

from typing import Any

from .collectors import fetch_json

BASE_URL = "https://api-web.nhle.com/v1"


class NHLResponseError(ValueError):
    """Raised when an NHL API response does not match expected structure."""


def _validate_game_collection(
    payload: dict[str, Any], *, endpoint: str, require_game_date: bool = True
) -> None:
    if not isinstance(payload, dict):
        raise NHLResponseError(f"{endpoint}: expected a JSON object.")
    games = payload.get("games")
    if not isinstance(games, list):
        raise NHLResponseError(f"{endpoint}: missing games array.")
    for index, game in enumerate(games):
        if not isinstance(game, dict):
            raise NHLResponseError(f"{endpoint}: game at index {index} is not an object.")
        if not isinstance(game.get("id"), int):
            raise NHLResponseError(f"{endpoint}: game at index {index} has no integer id.")
        if require_game_date and not isinstance(game.get("gameDate"), str):
            raise NHLResponseError(f"{endpoint}: game at index {index} has no gameDate.")
        if not isinstance(game.get("homeTeam"), dict) or not isinstance(game.get("awayTeam"), dict):
            raise NHLResponseError(f"{endpoint}: game at index {index} is missing team objects.")


def _validate_boxscore(payload: dict[str, Any], game_id: int) -> None:
    if not isinstance(payload, dict):
        raise NHLResponseError("Boxscore response did not return an object.")
    if payload.get("id") != game_id:
        raise NHLResponseError("Boxscore response game ID does not match the requested game.")
    if not isinstance(payload.get("gameDate"), str):
        raise NHLResponseError("Boxscore response is missing gameDate.")
    if not isinstance(payload.get("season"), int) or not isinstance(payload.get("gameType"), int):
        raise NHLResponseError("Boxscore response is missing valid season or gameType.")
    for side in ("homeTeam", "awayTeam"):
        if not isinstance(payload.get(side), dict):
            raise NHLResponseError(f"Boxscore response is missing {side}.")
    player_stats = payload.get("playerByGameStats")
    if not isinstance(player_stats, dict):
        raise NHLResponseError("Boxscore response is missing playerByGameStats.")
    for side in ("homeTeam", "awayTeam"):
        team_stats = player_stats.get(side)
        if not isinstance(team_stats, dict):
            raise NHLResponseError(f"Boxscore player statistics are missing {side}.")
        for group in ("forwards", "defense", "goalies"):
            players = team_stats.get(group)
            if not isinstance(players, list):
                raise NHLResponseError(f"Boxscore {side} {group} must be an array.")
            for index, player in enumerate(players):
                if not isinstance(player, dict) or not isinstance(player.get("playerId"), int):
                    raise NHLResponseError(
                        f"Boxscore {side} {group} player at index {index} has no integer playerId."
                    )


def fetch_schedule(date: str = "now") -> tuple[dict[str, Any], str, str]:
    """Fetch the NHL schedule for 'now' or a YYYY-MM-DD date."""
    if date != "now":
        from datetime import date as date_type
        try:
            date_type.fromisoformat(date)
        except (TypeError, ValueError) as exc:
            raise ValueError("date must be 'now' or YYYY-MM-DD.") from exc
    url = f"{BASE_URL}/schedule/{date}"
    payload, retrieved_at = fetch_json(url)
    if not isinstance(payload, dict):
        raise NHLResponseError("Schedule endpoint did not return an object.")
    if not isinstance(payload.get("gameWeek"), list):
        raise NHLResponseError("Schedule response missing gameWeek array.")
    for day in payload["gameWeek"]:
        if not isinstance(day, dict) or not isinstance(day.get("games"), list):
            raise NHLResponseError("Schedule gameWeek entry has an invalid games array.")
        day_date = day.get("date")
        if not isinstance(day_date, str):
            raise NHLResponseError("Schedule gameWeek entry is missing its date.")
        from datetime import date as date_type
        try:
            date_type.fromisoformat(day_date)
        except ValueError as exc:
            raise NHLResponseError("Schedule gameWeek entry has an invalid date.") from exc
        _validate_game_collection(
            {"games": day["games"]}, endpoint="schedule", require_game_date=False
        )
    return payload, retrieved_at, url


def fetch_scoreboard(date: str = "now") -> tuple[dict[str, Any], str, str]:
    """Fetch the NHL daily scoreboard for 'now' or a YYYY-MM-DD date."""
    if date != "now":
        from datetime import date as date_type
        try:
            date_type.fromisoformat(date)
        except (TypeError, ValueError) as exc:
            raise ValueError("date must be 'now' or YYYY-MM-DD.") from exc
    url = f"{BASE_URL}/score/{date}"
    payload, retrieved_at = fetch_json(url)
    if not isinstance(payload, dict):
        raise NHLResponseError("Scoreboard endpoint did not return an object.")
    _validate_game_collection(payload, endpoint="scoreboard")
    return payload, retrieved_at, url


def _validate_play_by_play(payload: dict[str, Any], game_id: int) -> None:
    """Validate the minimum structure needed for read-only event diagnostics."""
    if not isinstance(payload, dict):
        raise NHLResponseError("Play-by-play response did not return an object.")
    if payload.get("id") != game_id:
        raise NHLResponseError("Play-by-play response game ID does not match the requested game.")
    plays = payload.get("plays")
    if not isinstance(plays, list):
        raise NHLResponseError("Play-by-play response is missing a plays array.")
    for index, play in enumerate(plays):
        if not isinstance(play, dict):
            raise NHLResponseError(f"Play-by-play event at index {index} is not an object.")
        if not isinstance(play.get("typeDescKey"), str):
            raise NHLResponseError(
                f"Play-by-play event at index {index} is missing typeDescKey."
            )
        if "details" in play and not isinstance(play["details"], dict):
            raise NHLResponseError(
                f"Play-by-play event at index {index} has invalid details."
            )


def fetch_play_by_play(game_id: int) -> tuple[dict[str, Any], str, str]:
    """Fetch and validate one game's NHL play-by-play event feed."""
    if isinstance(game_id, bool) or not isinstance(game_id, int) or game_id <= 0:
        raise ValueError("game_id must be a positive integer.")
    url = f"{BASE_URL}/gamecenter/{game_id}/play-by-play"
    payload, retrieved_at = fetch_json(url)
    _validate_play_by_play(payload, game_id)
    return payload, retrieved_at, url


def fetch_play_by_play_observation(game_id: int) -> tuple[dict[str, Any], str, str]:
    """Fetch a gamecenter play-by-play observation with optional roster spots.

    Roster spots are retained as source-listed IDs only; this function does not
    infer team assignment, dressed status, or starting-goalie status.
    """
    if isinstance(game_id, bool) or not isinstance(game_id, int) or game_id <= 0:
        raise ValueError("game_id must be a positive integer.")
    url = f"{BASE_URL}/gamecenter/{game_id}/play-by-play"
    payload, retrieved_at = fetch_json(url)
    if not isinstance(payload, dict) or payload.get("id") != game_id:
        raise NHLResponseError("Play-by-play observation is not an object for the requested game ID.")
    if "plays" in payload and not isinstance(payload["plays"], list):
        raise NHLResponseError("Play-by-play observation plays must be an array when present.")
    if "rosterSpots" in payload:
        spots = payload["rosterSpots"]
        if not isinstance(spots, list):
            raise NHLResponseError("Play-by-play rosterSpots must be an array when present.")
        seen: set[int] = set()
        for index, spot in enumerate(spots):
            player_id = spot.get("playerId") if isinstance(spot, dict) else None
            if isinstance(player_id, bool) or not isinstance(player_id, int) or player_id <= 0:
                raise NHLResponseError(f"Play-by-play roster spot {index} has no valid playerId.")
            if player_id in seen:
                raise NHLResponseError(f"Play-by-play rosterSpots contains duplicate playerId {player_id}.")
            seen.add(player_id)
    return payload, retrieved_at, url


def fetch_boxscore_observation(game_id: int) -> tuple[dict[str, Any], str, str]:
    """Fetch gamecenter identity and optional pregame player statistics."""
    if isinstance(game_id, bool) or not isinstance(game_id, int) or game_id <= 0:
        raise ValueError("game_id must be a positive integer.")
    url = f"{BASE_URL}/gamecenter/{game_id}/boxscore"
    payload, retrieved_at = fetch_json(url)
    if not isinstance(payload, dict) or payload.get("id") != game_id:
        raise NHLResponseError("Boxscore observation is not an object for the requested game ID.")
    if not isinstance(payload.get("gameDate"), str):
        raise NHLResponseError("Boxscore observation is missing gameDate.")
    for side in ("homeTeam", "awayTeam"):
        if not isinstance(payload.get(side), dict):
            raise NHLResponseError(f"Boxscore observation is missing {side}.")
    if "playerByGameStats" in payload:
        stats = payload["playerByGameStats"]
        if not isinstance(stats, dict):
            raise NHLResponseError("Boxscore playerByGameStats must be an object when present.")
        for side in ("homeTeam", "awayTeam"):
            team = stats.get(side)
            if not isinstance(team, dict):
                raise NHLResponseError(f"Boxscore player statistics are missing {side}.")
            for group in ("forwards", "defense", "goalies"):
                players = team.get(group)
                if not isinstance(players, list):
                    raise NHLResponseError(f"Boxscore {side} {group} must be an array.")
                for index, player in enumerate(players):
                    if not isinstance(player, dict) or not isinstance(player.get("playerId"), int):
                        raise NHLResponseError(f"Boxscore {side} {group} player at index {index} has no integer playerId.")
    return payload, retrieved_at, url


def fetch_boxscore(game_id: int) -> tuple[dict[str, Any], str, str]:
    """Fetch and validate one completed or in-progress NHL game boxscore."""
    if isinstance(game_id, bool) or not isinstance(game_id, int) or game_id <= 0:
        raise ValueError("game_id must be a positive integer.")
    url = f"{BASE_URL}/gamecenter/{game_id}/boxscore"
    payload, retrieved_at = fetch_json(url)
    _validate_boxscore(payload, game_id)
    return payload, retrieved_at, url
