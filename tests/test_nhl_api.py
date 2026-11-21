import pytest

from nhl_research.nhl_api import (
    NHLResponseError,
    _validate_boxscore,
    _validate_game_collection,
    fetch_boxscore,
    fetch_boxscore_observation,
    fetch_play_by_play,
    _validate_play_by_play,
    fetch_schedule,
    fetch_scoreboard,
)


def _valid_boxscore(game_id=2024020001):
    empty_team_stats = {"forwards": [], "defense": [], "goalies": []}
    return {
        "id": game_id,
        "season": 20242025,
        "gameType": 2,
        "gameDate": "2024-10-04",
        "homeTeam": {"id": 7, "abbrev": "BUF"},
        "awayTeam": {"id": 1, "abbrev": "NJD"},
        "playerByGameStats": {
            "homeTeam": empty_team_stats,
            "awayTeam": empty_team_stats,
        },
    }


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


def test_boxscore_validation_accepts_valid_payload():
    _validate_boxscore(_valid_boxscore(), 2024020001)


def test_boxscore_validation_rejects_wrong_game_id():
    with pytest.raises(NHLResponseError, match="does not match"):
        _validate_boxscore(_valid_boxscore(), 2024020002)


def test_boxscore_validation_rejects_missing_player_statistics():
    payload = _valid_boxscore()
    del payload["playerByGameStats"]
    with pytest.raises(NHLResponseError, match="playerByGameStats"):
        _validate_boxscore(payload, 2024020001)


def test_boxscore_validation_rejects_player_without_id():
    payload = _valid_boxscore()
    payload["playerByGameStats"]["homeTeam"]["forwards"] = [{"goals": 1}]
    with pytest.raises(NHLResponseError, match="playerId"):
        _validate_boxscore(payload, 2024020001)


def test_fetch_boxscore_uses_game_id_and_validates(monkeypatch):
    from nhl_research import nhl_api

    payload = _valid_boxscore()
    monkeypatch.setattr(
        nhl_api,
        "fetch_json",
        lambda url: (payload, "2026-11-18T18:00:00+00:00"),
    )

    result, retrieved_at, url = fetch_boxscore(2024020001)

    assert result == payload
    assert retrieved_at == "2026-11-18T18:00:00+00:00"
    assert url.endswith("/gamecenter/2024020001/boxscore")


def test_fetch_boxscore_rejects_invalid_game_id():
    with pytest.raises(ValueError):
        fetch_boxscore(0)



def test_play_by_play_validation_accepts_goal_events():
    payload = {
        "id": 2024020001,
        "plays": [{
            "eventId": 1,
            "typeDescKey": "goal",
            "timeInPeriod": "12:34",
            "details": {"scoringPlayerId": 8470001, "emptyNet": True},
        }],
    }
    _validate_play_by_play(payload, 2024020001)


@pytest.mark.parametrize("payload", [
    {},
    {"id": 2024020002, "plays": []},
    {"id": 2024020001, "plays": {}},
    {"id": 2024020001, "plays": ["not-an-event"]},
    {"id": 2024020001, "plays": [{"typeDescKey": "goal", "details": []}]},
])
def test_play_by_play_validation_rejects_unexpected_shapes(payload):
    with pytest.raises(NHLResponseError):
        _validate_play_by_play(payload, 2024020001)


def test_fetch_play_by_play_uses_game_id_and_validates(monkeypatch):
    from nhl_research import nhl_api

    payload = {"id": 2024020001, "plays": []}
    monkeypatch.setattr(
        nhl_api,
        "fetch_json",
        lambda url: (payload, "2026-11-19T12:00:00+00:00"),
    )
    result, retrieved_at, url = fetch_play_by_play(2024020001)
    assert result == payload
    assert retrieved_at == "2026-11-19T12:00:00+00:00"
    assert url.endswith("/gamecenter/2024020001/play-by-play")


def test_fetch_play_by_play_rejects_invalid_game_id():
    with pytest.raises(ValueError):
        fetch_play_by_play(-1)


def test_boxscore_observation_accepts_missing_pregame_player_stats(monkeypatch):
    from nhl_research import nhl_api
    payload = {"id": 2024020001, "gameDate": "2024-10-04",
               "homeTeam": {"id": 7}, "awayTeam": {"id": 1}}
    monkeypatch.setattr(nhl_api, "fetch_json", lambda url: (payload, "2026-11-21T18:00:00Z"))
    result, _, url = fetch_boxscore_observation(2024020001)
    assert result == payload
    assert url.endswith("/gamecenter/2024020001/boxscore")


def test_boxscore_observation_rejects_malformed_stats_when_present(monkeypatch):
    from nhl_research import nhl_api
    payload = {"id": 2024020001, "gameDate": "2024-10-04",
               "homeTeam": {"id": 7}, "awayTeam": {"id": 1}, "playerByGameStats": {}}
    monkeypatch.setattr(nhl_api, "fetch_json", lambda url: (payload, "2026-11-21T18:00:00Z"))
    with pytest.raises(NHLResponseError, match="statistics are missing"):
        fetch_boxscore_observation(2024020001)
