import pytest

from nhl_research.nhl_api import (
    NHLResponseError,
    _validate_game_collection,
    fetch_schedule,
    fetch_scoreboard,
)


def test_game_collection_rejects_missing_games():
    with pytest.raises(NHLResponseError):
        _validate_game_collection({}, endpoint="test")


def test_game_collection_rejects_malformed_game():
    with pytest.raises(NHLResponseError):
        _validate_game_collection({"games": [{"id": "not-an-int"}]}, endpoint="test")


def test_game_collection_accepts_valid_game():
    _validate_game_collection(
        {"games": [{
            "id": 2026020001,
            "gameDate": "2026-10-07",
            "homeTeam": {},
            "awayTeam": {},
        }]},
        endpoint="test",
    )


def test_schedule_rejects_invalid_date():
    with pytest.raises(ValueError):
        fetch_schedule("not-a-date")


def test_scoreboard_rejects_invalid_date():
    with pytest.raises(ValueError):
        fetch_scoreboard("not-a-date")
