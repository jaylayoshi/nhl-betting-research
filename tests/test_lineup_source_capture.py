import csv
import json
from datetime import datetime, timezone

from nhl_research import lineup_source_capture as capture


def _schedule(path, rows):
    fields = [
        "observed_at_utc", "event_start_utc", "game_date", "game_id",
        "game_state", "schedule_state", "home_team_abbrev", "away_team_abbrev",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _game(game_id="2026020301", start="2026-11-21T23:00:00Z", **overrides):
    row = {
        "observed_at_utc": "2026-11-21T12:00:00Z",
        "event_start_utc": start,
        "game_date": "2026-11-21",
        "game_id": game_id,
        "game_state": "FUT",
        "schedule_state": "OK",
        "home_team_abbrev": "VAN",
        "away_team_abbrev": "EDM",
    }
    row.update(overrides)
    return row


def _payload(game_id=2026020301, game_date="2026-11-21"):
    return {
        "id": int(game_id),
        "gameDate": game_date,
        "season": 20262027,
        "gameType": 2,
        "homeTeam": {"id": 23, "abbrev": "VAN"},
        "awayTeam": {"id": 22, "abbrev": "EDM"},
        "playerByGameStats": {
            "homeTeam": {"forwards": [{"playerId": 1}], "defense": [{"playerId": 2}], "goalies": [{"playerId": 3}]},
            "awayTeam": {"forwards": [{"playerId": 4}], "defense": [], "goalies": [{"playerId": 5}]},
        },
    }


def test_capture_records_listed_players_but_never_confirms_participation(tmp_path, monkeypatch):
    schedule = tmp_path / "schedule.csv"
    output = tmp_path / "capture.csv"
    report = tmp_path / "report.json"
    db = tmp_path / "db.sqlite3"
    _schedule(schedule, [_game()])
    monkeypatch.setattr(capture, "fetch_boxscore_observation", lambda game_id: (_payload(), "2026-11-21T12:30:00Z", f"https://api-web.nhle.com/v1/gamecenter/{game_id}/boxscore"))
    result = capture.capture_upcoming_boxscores(
        schedule, db, output, report, now_utc=datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
    )
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert result["captured_games"] == 1
    assert len(rows) == 2
    van = next(row for row in rows if row["team_abbrev"] == "VAN")
    assert van["listed_player_rows"] == "3"
    assert van["participation_confirmation"] == "NOT_ESTABLISHED"
    assert van["capture_status"] == "BOXSCORE_CAPTURED"
    import sqlite3
    connection = sqlite3.connect(db)
    assert connection.execute("SELECT COUNT(*) FROM raw_snapshots").fetchone()[0] == 1
    connection.close()
    assert json.loads(report.read_text())["betting_status"] == "NO_BET"


def test_capture_skips_games_outside_window_or_not_future_ok(tmp_path, monkeypatch):
    schedule = tmp_path / "schedule.csv"
    _schedule(schedule, [
        _game("2026020301", "2026-11-21T11:00:00Z"),
        _game("2026020302", "2026-11-24T13:00:00Z"),
        _game("2026020303", "2026-11-21T23:00:00Z", game_state="LIVE"),
        _game("2026020304", "2026-11-21T23:00:00Z", schedule_state="TBD"),
    ])
    calls = []
    monkeypatch.setattr(capture, "fetch_boxscore_observation", lambda game_id: calls.append(game_id))
    result = capture.capture_upcoming_boxscores(
        schedule, tmp_path / "db.sqlite3", tmp_path / "out.csv", tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 12, tzinfo=timezone.utc),
    )
    assert calls == []
    assert result["scheduled_games_in_window"] == 0
    assert result["status"] == "NO_GAMES_IN_WINDOW"


def test_capture_records_identity_mismatch_as_failed_not_roster_evidence(tmp_path, monkeypatch):
    schedule = tmp_path / "schedule.csv"
    output = tmp_path / "out.csv"
    _schedule(schedule, [_game()])
    monkeypatch.setattr(capture, "fetch_boxscore_observation", lambda game_id: (_payload(game_date="2026-11-20"), "2026-11-21T12:30:00Z", "https://api-web.nhle.com/v1/gamecenter/2026020301/boxscore"))
    result = capture.capture_upcoming_boxscores(
        schedule, tmp_path / "db.sqlite3", output, tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 12, tzinfo=timezone.utc),
    )
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert result["failed_games"] == 1
    assert {row["capture_status"] for row in rows} == {"CAPTURE_FAILED"}
    assert {row["participation_confirmation"] for row in rows} == {"NOT_ESTABLISHED"}


def test_partial_fetch_failure_is_visible_and_does_not_abort_other_games(tmp_path, monkeypatch):
    schedule = tmp_path / "schedule.csv"
    _schedule(schedule, [_game(), _game("2026020302")])
    def fake_fetch(game_id):
        if game_id == 2026020302:
            raise RuntimeError("temporarily unavailable")
        return _payload(), "2026-11-21T12:30:00Z", "https://api-web.nhle.com/v1/gamecenter/2026020301/boxscore"
    monkeypatch.setattr(capture, "fetch_boxscore_observation", fake_fetch)
    result = capture.capture_upcoming_boxscores(
        schedule, tmp_path / "db.sqlite3", tmp_path / "out.csv", tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 12, tzinfo=timezone.utc),
    )
    assert result["captured_games"] == 1
    assert result["failed_games"] == 1
    assert result["status"] == "PARTIAL_CAPTURE"


def test_capture_records_pregame_boxscore_without_player_stats(tmp_path, monkeypatch):
    schedule = tmp_path / "schedule.csv"
    output = tmp_path / "capture.csv"
    _schedule(schedule, [_game()])
    payload = _payload()
    del payload["playerByGameStats"]
    monkeypatch.setattr(capture, "fetch_boxscore_observation",
        lambda game_id: (payload, "2026-11-21T12:30:00Z",
                         f"https://api-web.nhle.com/v1/gamecenter/{game_id}/boxscore"))
    result = capture.capture_upcoming_boxscores(
        schedule, tmp_path / "db.sqlite3", output, tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 12, tzinfo=timezone.utc))
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert result["captured_games"] == 1 and result["failed_games"] == 0
    assert {r["capture_status"] for r in rows} == {"BOXSCORE_CAPTURED_NO_PLAYER_STATS"}
    assert {r["player_stats_status"] for r in rows} == {"NOT_YET_AVAILABLE"}
    assert all(r["listed_player_rows"] == "" for r in rows)


def test_capture_preserves_error_message_for_failed_request(tmp_path, monkeypatch):
    schedule = tmp_path / "schedule.csv"
    output = tmp_path / "capture.csv"
    _schedule(schedule, [_game()])
    monkeypatch.setattr(capture, "fetch_boxscore_observation",
                        lambda game_id: (_ for _ in ()).throw(RuntimeError("diagnostic detail")))
    capture.capture_upcoming_boxscores(
        schedule, tmp_path / "db.sqlite3", output, tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 12, tzinfo=timezone.utc))
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert all(r["error_message"] == "diagnostic detail" for r in rows)
