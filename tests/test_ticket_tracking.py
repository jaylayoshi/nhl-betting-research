import sqlite3

import pytest

from nhl_research.ticket_tracking import (
    add_ticket, build_report, connect, record_leg_result, record_ticket_result,
)


def _leg(game_id="GAME1", **overrides):
    return {
        "game_id": game_id, "game_date": "2026-11-25", "player_id": "8478402",
        "player_name": "Example Player", "market": "player_sog", "line": 2.5,
        "side": "OVER", "model_probability": 0.61, "model_version": "test-v1",
        "accepted_decimal_odds": 1.9,
    } | overrides


def _ticket(connection, ticket_type="SINGLE", legs=None):
    return add_ticket(
        connection, sportsbook="Bet365", ticket_type=ticket_type,
        accepted_total_decimal_odds=1.9, stake=10,
        legs=legs or [_leg()], placed_at_utc="2026-11-25T18:00:00Z",
    )


def test_add_ticket_and_leg_creates_pending_append_only_records(tmp_path):
    db = connect(tmp_path / "private" / "tickets.sqlite3")
    ticket_id = _ticket(db)
    ticket = db.execute("SELECT * FROM tickets WHERE ticket_id=?", (ticket_id,)).fetchone()
    leg = db.execute("SELECT * FROM legs WHERE ticket_id=?", (ticket_id,)).fetchone()
    pending = db.execute("SELECT result FROM leg_result_events WHERE leg_id=?", (leg["leg_id"],)).fetchone()

    assert ticket["ticket_type"] == "SINGLE"
    assert ticket["stake"] == 10
    assert leg["model_probability"] == pytest.approx(0.61)
    assert pending["result"] == "PENDING"
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE tickets SET stake=20 WHERE ticket_id=?", (ticket_id,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM legs WHERE ticket_id=?", (ticket_id,))


def test_records_leg_and_ticket_results_without_overwriting_history(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    ticket_id = _ticket(db)
    leg_id = db.execute("SELECT leg_id FROM legs WHERE ticket_id=?", (ticket_id,)).fetchone()[0]

    record_leg_result(db, leg_id=leg_id, result="WON",
                      recorded_at_utc="2026-11-26T04:00:00Z", actual_stat=4)
    record_ticket_result(db, ticket_id=ticket_id, result="WON",
                         recorded_at_utc="2026-11-26T04:01:00Z", returned_amount=19)

    report = build_report(db)
    assert report["ticket_count"] == 1
    assert report["leg_results"]["WON"] == 1
    assert report["ticket_results"]["WON"] == 1
    assert report["net"] == pytest.approx(9)
    assert report["roi"] == pytest.approx(0.9)
    assert report["betting_status"] == "NO_BET"
    assert db.execute("SELECT COUNT(*) FROM leg_result_events WHERE leg_id=?", (leg_id,)).fetchone()[0] == 2


def test_separates_same_game_and_multi_game_parlays(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    _ticket(db, "SAME_GAME_PARLAY", [_leg("GAME1"), _leg("GAME1", player_id="2")])
    _ticket(db, "MULTI_GAME_PARLAY", [_leg("GAME1"), _leg("GAME2", player_id="3")])
    report = build_report(db)
    assert report["ticket_count"] == 2
    assert report["by_ticket_type"] == {}


def test_validates_ticket_type_leg_count_and_parlay_game_identity(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    with pytest.raises(ValueError, match="exactly one"):
        _ticket(db, "SINGLE", [_leg(), _leg(player_id="2")])
    with pytest.raises(ValueError, match="same game_id"):
        _ticket(db, "SAME_GAME_PARLAY", [_leg("GAME1"), _leg("GAME2", player_id="2")])
    with pytest.raises(ValueError, match="at least two"):
        _ticket(db, "MULTI_GAME_PARLAY", [_leg("GAME1"), _leg("GAME1", player_id="2")])
    with pytest.raises(ValueError, match="explicitly use UTC"):
        add_ticket(db, sportsbook="Book", ticket_type="SINGLE",
                   accepted_total_decimal_odds=2, stake=5, legs=[_leg()],
                   placed_at_utc="2026-11-25T18:00:00")


def test_rejects_invalid_probability_and_unknown_result_ids(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    with pytest.raises(ValueError, match="between 0 and 1"):
        _ticket(db, legs=[_leg(model_probability=1.2)])
    with pytest.raises(ValueError, match="Unknown leg_id"):
        record_leg_result(db, leg_id="missing", result="WON",
                          recorded_at_utc="2026-11-26T04:00:00Z")
    with pytest.raises(ValueError, match="Unknown ticket_id"):
        record_ticket_result(db, ticket_id="missing", result="WON",
                             recorded_at_utc="2026-11-26T04:00:00Z")


def test_roi_excludes_settled_tickets_without_actual_return_amount(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    ticket_id = _ticket(db)
    record_ticket_result(db, ticket_id=ticket_id, result="LOST",
                         recorded_at_utc="2026-11-26T04:00:00Z")
    report = build_report(db)
    assert report["settled_ticket_count"] == 1
    assert report["settled_tickets_with_return_data"] == 0
    assert report["roi"] is None



def test_template_command_writes_starter_json(tmp_path):
    import json
    from nhl_research.ticket_tracking import main

    output = tmp_path / "ticket.json"
    assert main(["template", "--output", str(output)]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["ticket_type"] == "SINGLE"
    assert len(payload["legs"]) == 1
    assert payload["currency"] == "CAD"


def test_cli_add_ticket_then_report(tmp_path, capsys):
    import json
    from nhl_research.ticket_tracking import main

    database = tmp_path / "private" / "tickets.sqlite3"
    payload = {
        "sportsbook": "Bet365",
        "ticket_type": "SINGLE",
        "accepted_total_decimal_odds": 1.9,
        "stake": 10,
        "placed_at_utc": "2026-11-25T18:00:00Z",
        "legs": [_leg()],
    }
    source = tmp_path / "ticket.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    assert main(["--database", str(database), "add-ticket", "--input", str(source)]) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["status"] == "RECORDED"
    assert len(created["leg_ids"]) == 1

    assert main(["--database", str(database), "report"]) == 0
    report_output = capsys.readouterr().out
    assert '"ticket_count": 1' in report_output
    assert "NO_BET" in report_output


def test_cli_rejects_invalid_ticket_json(tmp_path):
    import json
    from nhl_research.ticket_tracking import main

    source = tmp_path / "ticket.json"
    source.write_text(json.dumps({"bad": "payload"}), encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["--database", str(tmp_path / "tickets.sqlite3"),
              "add-ticket", "--input", str(source)])



def test_report_groups_settled_leg_performance_by_market_and_side(tmp_path):
    db = connect(tmp_path / "tickets.sqlite3")
    outcomes = [
        (0.6, "WON"),
        (0.7, "LOST"),
        (0.9, "PUSH"),
    ]
    for index, (probability, result) in enumerate(outcomes):
        ticket_id = _ticket(db, legs=[_leg(model_probability=probability)])
        leg_id = db.execute(
            "SELECT leg_id FROM legs WHERE ticket_id=?", (ticket_id,)
        ).fetchone()["leg_id"]
        record_leg_result(
            db, leg_id=leg_id, result=result,
            recorded_at_utc=f"2026-11-26T0{index + 1}:00:00Z",
        )

    # An unsettled leg must not enter the market-performance denominators.
    _ticket(db, legs=[_leg(model_probability=0.8)])

    report = build_report(db)
    summary = report["by_market_side"]["player_sog|OVER"]

    assert summary["settled_legs"] == 3
    assert summary["won"] == 1
    assert summary["lost"] == 1
    assert summary["push"] == 1
    assert summary["void"] == 0
    assert summary["decisive_legs"] == 2
    assert summary["hit_rate"] == pytest.approx(0.5)
    assert summary["model_probability_count"] == 2
    assert summary["mean_model_probability"] == pytest.approx(0.65)
    assert summary["brier_score"] == pytest.approx(0.325)
    assert report["betting_status"] == "NO_BET"
