import csv
import json

import pytest

from nhl_research.former_team_context import build_former_team_context

TRADE_FIELDS = [
    "player_id", "former_team_abbrev", "new_team_abbrev", "trade_date",
    "review_status", "source_name", "source_url", "source_published_at_utc",
    "retrieved_at_utc", "evidence_note",
]
SLATE_FIELDS = [
    "game_id", "game_date", "player_id", "player_name",
    "team_abbrev", "opponent_abbrev",
]
HISTORY_FIELDS = ["game_id", "game_date", "team_abbrev"]


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _trade(status="CONFIRMED", trade_date="2026-10-01"):
    return {
        "player_id": "8470001",
        "former_team_abbrev": "BOS",
        "new_team_abbrev": "VAN",
        "trade_date": trade_date,
        "review_status": status,
        "source_name": "Official team announcement",
        "source_url": "https://example.com/trade-announcement",
        "source_published_at_utc": "2026-10-01T18:00:00Z",
        "retrieved_at_utc": "2026-10-01T18:05:00Z",
        "evidence_note": "Official announcement confirms trade from BOS to VAN.",
    }


def _slate():
    return {
        "game_id": "2027000100",
        "game_date": "2026-10-15",
        "player_id": "8470001",
        "player_name": "Sample Player",
        "team_abbrev": "VAN",
        "opponent_abbrev": "BOS",
    }


def _history():
    return [
        {"game_id": "2026000001", "game_date": "2026-09-20", "team_abbrev": "VAN"},
        {"game_id": "2026000001", "game_date": "2026-09-20", "team_abbrev": "EDM"},
    ]


def _run(tmp_path, trades=None, slate=None, history=None):
    trade_path = tmp_path / "trades.csv"
    slate_path = tmp_path / "slate.csv"
    history_path = tmp_path / "history.csv"
    _write(trade_path, TRADE_FIELDS, [_trade()] if trades is None else trades)
    _write(slate_path, SLATE_FIELDS, [_slate()] if slate is None else slate)
    _write(history_path, HISTORY_FIELDS, _history() if history is None else history)
    output = tmp_path / "out.csv"
    report = tmp_path / "report.json"
    result = build_former_team_context(trade_path, slate_path, history_path, output, report)
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return result, rows, json.loads(report.read_text(encoding="utf-8"))


def test_confirms_first_former_team_meeting_when_no_prior_matchup(tmp_path):
    result, rows, report = _run(tmp_path)
    assert result["former_team_first_meeting_flags"] == 1
    assert rows[0]["flag"] == "FORMER_TEAM_FIRST_MEETING"
    assert rows[0]["status"] == "CONFIRMED"
    assert rows[0]["prior_team_meetings_since_trade"] == "0"
    assert report["betting_status"] == "NO_BET"


def test_does_not_flag_when_teams_already_met_after_trade(tmp_path):
    history = _history() + [
        {"game_id": "2026000002", "game_date": "2026-10-10", "team_abbrev": "VAN"},
        {"game_id": "2026000002", "game_date": "2026-10-10", "team_abbrev": "BOS"},
    ]
    _, rows, _ = _run(tmp_path, history=history)
    assert rows[0]["flag"] == ""
    assert rows[0]["status"] == "NOT_FIRST_MEETING"
    assert rows[0]["prior_team_meetings_since_trade"] == "1"


def test_unverified_trade_never_produces_positive_flag(tmp_path):
    _, rows, _ = _run(tmp_path, trades=[_trade(status="UNVERIFIED")])
    assert rows[0]["flag"] == ""
    assert rows[0]["status"] == "UNVERIFIED"


def test_history_starting_after_trade_makes_first_meeting_unavailable(tmp_path):
    history = [
        {"game_id": "2026000001", "game_date": "2026-10-05", "team_abbrev": "VAN"},
        {"game_id": "2026000001", "game_date": "2026-10-05", "team_abbrev": "EDM"},
    ]
    _, rows, _ = _run(tmp_path, history=history)
    assert rows[0]["flag"] == ""
    assert rows[0]["status"] == "DATA_UNAVAILABLE"


def test_no_matching_trade_is_not_found(tmp_path):
    _, rows, _ = _run(tmp_path, trades=[])
    assert rows[0]["flag"] == ""
    assert rows[0]["status"] == "NOT_FOUND"


def test_rejects_non_https_trade_source(tmp_path):
    bad = _trade()
    bad["source_url"] = "http://example.com/trade"
    with pytest.raises(ValueError, match="must use HTTPS"):
        _run(tmp_path, trades=[bad])
