import sqlite3

from nhl_research.ticket_tracking import connect, build_report
from nhl_research.ticket_tracker_import import import_backup


def _browser_ticket(**overrides):
    ticket = {
        "id": "browser-ticket-001", "book": "Bet365", "type": "SINGLE",
        "placed": "2026-11-27T23:13:00Z", "stake": 10, "odds": 1.9,
        "result": "WON", "returned": 18, "settledAt": "2026-11-28T00:00:00Z",
        "legs": [{
            "game_id": "2026020001", "game_date": "2026-11-27",
            "player_id": "8478402", "player": "Example Player",
            "market": "player_shots_on_goal", "line": 2.5, "side": "OVER",
            "american": -110, "probability": 0.61, "result": "WON", "actual": "4",
        }],
    }
    ticket.update(overrides)
    return ticket


def test_imports_browser_backup_and_records_settlement_once(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    payload = {"format": "nhl-ticket-tracker-v1", "tickets": [_browser_ticket()]}
    first = import_backup(db, payload)
    second = import_backup(db, payload)

    assert first["imported"] == 1
    assert first["rejected"] == []
    assert second["imported"] == 0
    assert second["already_imported"] == 1
    report = build_report(db)
    assert report["ticket_count"] == 1
    assert report["settled_ticket_count"] == 1
    assert report["net"] == 8
    assert report["roi"] == 0.8
    assert report["betting_status"] == "NO_BET"
    assert db.execute("SELECT COUNT(*) FROM ticket_result_events").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM leg_result_events").fetchone()[0] == 2


def test_rejects_browser_test_ticket_and_does_not_write_ledger(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    test_ticket = _browser_ticket(legs=[{
        "game_id": "", "game_date": "2026-11-27", "player_id": "",
        "player": "TEST PLAYER", "market": "player_shots_on_goal",
        "line": 2.5, "side": "OVER",
    }])
    report = import_backup(db, {"format": "nhl-ticket-tracker-v1", "tickets": [test_ticket]})

    assert report["imported"] == 0
    assert len(report["rejected"]) == 1
    assert "real numeric NHL player ID" in report["rejected"][0]["reason"]
    assert build_report(db)["ticket_count"] == 0


def test_rejects_wrong_backup_format(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    try:
        import_backup(db, {"format": "unknown", "tickets": []})
    except ValueError as exc:
        assert "Unsupported backup format" in str(exc)
    else:
        raise AssertionError("Unsupported format was accepted")
