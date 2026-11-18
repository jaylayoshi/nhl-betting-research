"""NHL public web API endpoints and conservative response validation.

The NHL web API is not treated as a versioned, guaranteed public contract.
Keep raw responses and fail closed when the response shape is unexpected.
"""

from __future__ import annotations

from typing import Any

from .collectors import fetch_json, SourceFetchError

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
    # Schedule responses are organized into gameWeek entries rather than
    # guaranteeing a top-level 'games' field across API revisions.
    if not isinstance(payload.get("gameWeek"), list):
        raise NHLResponseError("Schedule response missing gameWeek array.")
    for day in payload["gameWeek"]:
        if not isinstance(day, dict) or not isinstance(day.get("games"), list):
            raise NHLResponseError("Schedule gameWeek entry has an invalid games array.")
        # The schedule API places the calendar date on the gameWeek day,
        # not necessarily on each nested game object.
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
