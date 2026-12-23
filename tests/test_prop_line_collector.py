import pytest

from nhl_research.prop_line_collector import collect_observations


SCHEDULE = [{
    "game_id": "2026020361",
    "game_date": "2026-11-21",
    "event_start_utc": "2026-11-21T23:00:00Z",
    "home_team_abbrev": "FLA",
    "away_team_abbrev": "BUF",
}]


def _outcome(side, outcome_id, **extra):
    return {
        "name": side,
        "description": "Example Player",
        "player_id": "nhl:8478402",
        "point": 2.5,
        "price": -110,
        "outcome_id": outcome_id,
        "book_outcome_id": "book-" + outcome_id,
        "book_updated_at": "2026-11-21T18:00:00Z",
        **extra,
    }


def _payload():
    return [{
        "id": "754436",
        "home_team": "Florida Panthers",
        "away_team": "Buffalo Sabres",
        "commence_time": "2026-11-21T23:00:00Z",
        "bookmakers": [
            {
                "key": "draftkings",
                "markets": [{
                    "key": "player_shots_on_goal",
                    "last_update": "2026-11-21T18:00:00Z",
                    "outcomes": [
                        _outcome("Over", "over-1"),
                        _outcome("Under", "under-1"),
                    ],
                }],
            },
            {
                "key": "prizepicks",
                "markets": [{
                    "key": "player_shots_on_goal",
                    "outcomes": [_outcome("Over", "dfs-1")],
                }],
            },
        ],
    }]


def test_collects_conventional_two_way_quotes_with_canonical_game_and_player_ids():
    rows, report = collect_observations(
        _payload(), SCHEDULE, captured_at="2026-11-21T18:05:00Z"
    )

    assert len(rows) == 2
    assert {row["game_id"] for row in rows} == {"2026020361"}
    assert {row["player_id"] for row in rows} == {"8478402"}
    assert {row["sportsbook"] for row in rows} == {"draftkings"}
    assert {row["market_type"] for row in rows} == {"player_sog"}
    assert {row["line"] for row in rows} == {2.5}
    assert {row["side"] for row in rows} == {"OVER", "UNDER"}
    assert {row["american_odds"] for row in rows} == {-110}
    assert all(row["observed_at_utc"] == "2026-11-21T18:00:00Z" for row in rows)
    assert all(row["captured_at_utc"] == "2026-11-21T18:05:00Z" for row in rows)
    assert report["excluded_book_keys"] == ["prizepicks"]
    assert report["betting_status"] == "NO_BET"


def test_excludes_missing_player_id_and_never_repairs_by_name():
    payload = _payload()
    payload[0]["bookmakers"][0]["markets"][0]["outcomes"][0]["player_id"] = None

    rows, report = collect_observations(
        payload, SCHEDULE, captured_at="2026-11-21T18:05:00Z"
    )

    assert len(rows) == 1
    assert report["missing_player_id_rows"] == 1
    assert rows[0]["player_id"] == "8478402"


def test_excludes_threshold_style_outcomes_without_numeric_line():
    payload = _payload()
    outcome = _outcome("3+ Shots on Goal", "threshold-1")
    outcome["point"] = None
    payload[0]["bookmakers"][0]["markets"][0]["outcomes"] = [outcome]

    rows, report = collect_observations(
        payload, SCHEDULE, captured_at="2026-11-21T18:05:00Z"
    )

    assert rows == []
    assert report["invalid_line_rows"] == 1
    assert report["status"] == "NO_ELIGIBLE_QUOTES"


def test_excludes_quote_without_provider_timestamp_instead_of_using_capture_time():
    payload = _payload()
    for outcome in payload[0]["bookmakers"][0]["markets"][0]["outcomes"]:
        outcome.pop("book_updated_at")
    payload[0]["bookmakers"][0]["markets"][0].pop("last_update")

    rows, report = collect_observations(
        payload, SCHEDULE, captured_at="2026-11-21T18:05:00Z"
    )

    assert rows == []
    assert report["missing_quote_timestamp_rows"] == 2


def test_excludes_quote_at_or_after_event_start():
    payload = _payload()
    payload[0]["bookmakers"][0]["markets"][0]["last_update"] = "2026-11-21T23:00:00Z"
    for outcome in payload[0]["bookmakers"][0]["markets"][0]["outcomes"]:
        outcome.pop("book_updated_at")

    rows, report = collect_observations(
        payload, SCHEDULE, captured_at="2026-11-21T23:00:00Z"
    )

    assert rows == []
    assert report["quotes_at_or_after_event_start"] == 2


def test_rejects_event_that_cannot_be_reconciled_to_schedule():
    payload = _payload()
    payload[0]["commence_time"] = "2026-11-21T23:01:00Z"

    with pytest.raises(ValueError, match="found 0"):
        collect_observations(payload, SCHEDULE, captured_at="2026-11-21T18:05:00Z")


def test_deduplicates_identical_market_side_quotes_in_same_capture():
    payload = _payload()
    payload[0]["bookmakers"][0]["markets"][0]["outcomes"] = [
        _outcome("Over", "over-1"),
        _outcome("Over", "over-2"),
    ]

    rows, report = collect_observations(
        payload, SCHEDULE, captured_at="2026-11-21T18:05:00Z"
    )

    assert len(rows) == 1
    assert rows[0]["american_odds"] == -110
    assert rows[0]["provider_outcome_id"] == "over-1"
    assert report["identical_duplicate_quote_rows"] == 1
    assert report["eligible_book_quote_rows"] == 1


def test_rejects_conflicting_duplicate_market_side_quotes_in_same_capture():
    payload = _payload()
    payload[0]["bookmakers"][0]["markets"][0]["outcomes"] = [
        _outcome("Over", "over-1"),
        _outcome("Over", "over-2", price=-105),
    ]

    with pytest.raises(ValueError, match="Conflicting duplicate sportsbook market-side quote"):
        collect_observations(payload, SCHEDULE, captured_at="2026-11-21T18:05:00Z")


def test_does_not_accept_non_american_non_integer_or_zero_prices():
    payload = _payload()
    payload[0]["bookmakers"][0]["markets"][0]["outcomes"] = [
        _outcome("Over", "over-1", price=1.91),
        _outcome("Under", "under-1", price=0),
    ]

    rows, report = collect_observations(
        payload, SCHEDULE, captured_at="2026-11-21T18:05:00Z"
    )

    assert rows == []
    assert report["invalid_price_rows"] == 2


@pytest.mark.parametrize("book_key", ["betrivers", "ballybet", "betparx", "caesars", "circa"])
def test_accepts_documented_conventional_sportsbook_keys(book_key):
    payload = _payload()
    payload[0]["bookmakers"][0]["key"] = book_key

    rows, report = collect_observations(
        payload, SCHEDULE, captured_at="2026-11-21T18:05:00Z"
    )

    assert len(rows) == 2
    assert {row["sportsbook"] for row in rows} == {book_key}
    assert report["conventional_books_seen"] == [book_key]
    assert report["excluded_book_quote_rows"] == 1
    assert report["excluded_book_keys"] == ["prizepicks"]
