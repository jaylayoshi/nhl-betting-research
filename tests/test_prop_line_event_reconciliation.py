import pytest

from nhl_research.prop_line_event_reconciliation import (
    reconcile_event,
    reconcile_events,
)


SCHEDULE = [{
    "game_id": "2026020361",
    "game_date": "2026-11-21",
    "event_start_utc": "2026-11-21T23:00:00Z",
    "home_team_abbrev": "FLA",
    "away_team_abbrev": "BUF",
}]


def test_maps_exact_provider_event_to_canonical_nhl_game():
    result = reconcile_event({
        "id": "754436",
        "home_team": "Florida Panthers",
        "away_team": "Buffalo Sabres",
        "commence_time": "2026-11-21T23:00:00Z",
    }, SCHEDULE)

    assert result == {
        "provider_event_id": "754436",
        "game_id": "2026020361",
        "game_date": "2026-11-21",
        "event_start_utc": "2026-11-21T23:00:00Z",
        "home_team_abbrev": "FLA",
        "away_team_abbrev": "BUF",
        "match_method": "exact_home_away_utc_start",
        "match_status": "MATCHED",
    }


def test_rejects_wrong_start_time_even_when_teams_match():
    event = {
        "id": "754436",
        "home_team": "Florida Panthers",
        "away_team": "Buffalo Sabres",
        "commence_time": "2026-11-21T23:01:00Z",
    }
    with pytest.raises(ValueError, match="found 0"):
        reconcile_event(event, SCHEDULE)


def test_rejects_reversed_home_away_teams():
    event = {
        "id": "754436",
        "home_team": "Buffalo Sabres",
        "away_team": "Florida Panthers",
        "commence_time": "2026-11-21T23:00:00Z",
    }
    with pytest.raises(ValueError, match="found 0"):
        reconcile_event(event, SCHEDULE)


def test_rejects_unknown_team_name_instead_of_fuzzy_matching():
    event = {
        "id": "754436",
        "home_team": "Florida",
        "away_team": "Buffalo Sabres",
        "commence_time": "2026-11-21T23:00:00Z",
    }
    with pytest.raises(ValueError, match="Unrecognized PropLine team name"):
        reconcile_event(event, SCHEDULE)


def test_rejects_ambiguous_schedule_match():
    with pytest.raises(ValueError, match="found 2"):
        reconcile_event({
            "id": "754436",
            "home_team": "Florida Panthers",
            "away_team": "Buffalo Sabres",
            "commence_time": "2026-11-21T23:00:00Z",
        }, SCHEDULE + [dict(SCHEDULE[0])])


def test_batch_rejects_duplicate_provider_or_game_identity():
    event = {
        "id": "754436",
        "home_team": "Florida Panthers",
        "away_team": "Buffalo Sabres",
        "commence_time": "2026-11-21T23:00:00Z",
    }
    with pytest.raises(ValueError, match="Duplicate PropLine provider event IDs"):
        reconcile_events([event, event], SCHEDULE)
