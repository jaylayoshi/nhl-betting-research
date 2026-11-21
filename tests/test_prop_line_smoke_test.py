from nhl_research.prop_line_smoke_test import inspect_payload


def test_inspects_nhl_props_and_stable_player_ids():
    payload = [{
        "id": "provider-event-1",
        "home_team": "Boston Bruins",
        "away_team": "Toronto Maple Leafs",
        "commence_time": "2026-11-22T00:00:00Z",
        "bookmakers": [{
            "key": "draftkings",
            "markets": [
                {"key": "player_shots_on_goal", "outcomes": [
                    {"name": "Over", "description": "Example Skater", "player_id": "nhl:8478402", "point": 2.5, "price": -110},
                    {"name": "Under", "description": "Example Skater", "player_id": "nhl:8478402", "point": 2.5, "price": -110},
                ]},
                {"key": "goalie_saves", "outcomes": [
                    {"name": "Over", "description": "Example Goalie", "player_id": None, "point": 27.5, "price": -105},
                ]},
                {"key": "h2h", "outcomes": [{"name": "Boston Bruins", "price": -120}]},
            ],
        }],
    }]

    report = inspect_payload(payload, {"X-Daily-Limit": "1000", "X-Daily-Remaining": "999"})

    assert report["events_returned"] == 1
    assert report["events_with_complete_identity"] == 1
    assert report["event_identity_records"] == [{
        "provider_event_id": "provider-event-1",
        "home_team": "Boston Bruins",
        "away_team": "Toronto Maple Leafs",
        "commence_time": "2026-11-22T00:00:00Z",
        "home_team_id_present": False,
        "away_team_id_present": False,
    }]
    assert report["bookmaker_keys"] == ["draftkings"]
    assert report["market_rows_by_key"] == {"goalie_saves": 1, "player_shots_on_goal": 1}
    assert report["outcomes_seen"] == 3
    assert report["unique_nonempty_player_ids"] == 1
    assert report["missing_player_id_outcomes"] == 1
    assert report["player_id_prefix_counts"] == {"nhl": 2}
    assert report["player_id_suffix_formats"] == {"numeric": 2}
    assert report["numeric_player_id_suffixes"] == ["8478402"]
    assert report["quota"]["daily_limit"] == "1000"
    assert report["betting_status"] == "NO_BET"


def test_empty_market_slate_is_valid_connectivity_result():
    report = inspect_payload([{
        "id": "provider-event-2", "home_team": "A", "away_team": "B",
        "commence_time": "2026-11-22T00:00:00Z", "bookmakers": [],
    }])
    assert report["status"] == "API_CONNECTED_NO_MARKETS_IN_RESPONSE"
    assert report["requested_market_rows"] == 0


def test_rejects_unexpected_response_shape():
    import pytest
    with pytest.raises(ValueError, match="Unexpected PropLine odds response"):
        inspect_payload({"unexpected": True})
