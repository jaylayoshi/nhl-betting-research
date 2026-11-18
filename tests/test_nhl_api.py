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



def test_schedule_accepts_game_without_game_date_when_day_has_date(monkeypatch):
    from nhl_research import nhl_api

    payload = {
        "gameWeek": [{
            "date": "2026-11-18",
            "games": [{
                "id": 2026020001,
                "homeTeam": {},
                "awayTeam": {},
            }],
        }]
    }
    monkeypatch.setattr(
        nhl_api,
        "fetch_json",
        lambda url: (payload, "2026-11-18T18:00:00+00:00"),
    )

    result, retrieved_at, url = fetch_schedule("now")

    assert result == payload
    assert retrieved_at == "2026-11-18T18:00:00+00:00"
    assert url.endswith("/schedule/now")


def test_schedule_rejects_game_week_entry_without_valid_date(monkeypatch):
    from nhl_research import nhl_api

    payload = {"gameWeek": [{"date": "not-a-date", "games": []}]}
    monkeypatch.setattr(
        nhl_api,
        "fetch_json",
        lambda url: (payload, "2026-11-18T18:00:00+00:00"),
    )

    with pytest.raises(NHLResponseError, match="invalid date"):
        fetch_schedule("now")
