import csv
import json

from nhl_research.nhl_projected_lineup_capture import capture_projected_lineups


def _schedule(path, *, start="2026-11-21T20:00:00Z", state="FUT", away="EDM", game_date="2026-11-21"):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "event_start_utc", "game_date", "game_id", "game_state",
            "schedule_state", "home_team_abbrev", "away_team_abbrev",
        ])
        writer.writeheader()
        writer.writerow({
            "event_start_utc": start, "game_date": game_date,
            "game_id": "2026020001", "game_state": state, "schedule_state": "OK",
            "home_team_abbrev": "CAR", "away_team_abbrev": away,
        })


HTML = """
<html><body>
<nav>Oilers projected lineup should not be captured from navigation</nav>
<article>
<h1>Projected lineups, starting goalies for today</h1>
<p>By NHL.com</p>
<p>November 21, 2026</p>
<h2>OILERS (17-4-3) at HURRICANES (16-3-3)</h2>
<h3>Oilers projected lineup</h3>
<p>Player One -- Player Two -- Player Three</p>
<p>Player Four -- Player Five</p>
<p>Goalie One</p>
<p>Goalie Two</p>
<p>Scratched: Player Six</p>
<h3>Hurricanes projected lineup</h3>
<p>Player Seven -- Player Eight</p>
<p>Goalie Three</p>
<p>Scratched: Player Nine</p>
<p>Status report</p>
<p>Player Ten is day to day.</p>
</article></body></html>
"""


def test_capture_matches_official_projected_players_as_expected_only(tmp_path):
    schedule = tmp_path / "schedule.csv"
    output = tmp_path / "candidates.csv"
    report_path = tmp_path / "report.json"
    _schedule(schedule)
    report = capture_projected_lineups(
        schedule, output, report_path, html_text=HTML,
        captured_at_utc="2026-11-21T19:00:00Z",
    )
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert report["status"] == "CAPTURED"
    assert report["article_published_date"] == "November 21, 2026"
    assert report["matched_games"] == 1
    assert len(rows) == 10
    assert {r["participation_status"] for r in rows} == {"EXPECTED"}
    assert {r["source_evidence_type"] for r in rows} == {"OFFICIAL_PROJECTED_LINEUP"}
    assert all(r["player_id"] == "" for r in rows)
    assert all(r["position_group"] == "UNRESOLVED" for r in rows)
    assert all(r["identity_resolution_status"] == "PLAYER_ID_NOT_RESOLVED" for r in rows)
    assert not any(r["player_name"] in {"Player Six", "Player Nine", "Player Ten"} for r in rows)
    assert {r["team_abbrev"] for r in rows} == {"EDM", "CAR"}
    saved = json.loads(report_path.read_text(encoding="utf-8"))
    assert saved["confirmed_rows"] == 0
    assert saved["permanent_ledger_modified"] is False
    assert saved["betting_status"] == "NO_BET"


def test_capture_does_not_match_a_started_game(tmp_path):
    schedule = tmp_path / "schedule.csv"
    output = tmp_path / "candidates.csv"
    _schedule(schedule, start="2026-11-21T18:00:00Z")
    report = capture_projected_lineups(
        schedule, output, tmp_path / "report.json", html_text=HTML,
        captured_at_utc="2026-11-21T19:00:00Z",
    )
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows == []
    assert report["matched_games"] == 0
    assert report["status"] == "NO_FUTURE_GAMES_ON_SOURCE_DATE"
    assert report["source_date_schedule_games"] == 1
    assert report["date_matched_future_games"] == 0
    assert report["betting_status"] == "NO_BET"


def test_unmatched_team_pair_is_reported_without_name_only_game_match(tmp_path):
    schedule = tmp_path / "schedule.csv"
    output = tmp_path / "candidates.csv"
    _schedule(schedule, away="FLA")
    html = HTML
    report = capture_projected_lineups(
        schedule, output, tmp_path / "report.json", html_text=html,
        captured_at_utc="2026-11-21T19:00:00Z",
    )
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows == []
    assert report["matched_games"] == 0
    assert report["unmatched_matchups"] == ["CAR/EDM"]


def test_stale_article_date_cannot_match_a_future_rematch(tmp_path):
    schedule = tmp_path / "schedule.csv"
    output = tmp_path / "candidates.csv"
    _schedule(schedule, start="2026-11-22T20:00:00Z", game_date="2026-11-22")
    report = capture_projected_lineups(
        schedule, output, tmp_path / "report.json", html_text=HTML,
        captured_at_utc="2026-11-21T19:00:00Z",
    )
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows == []
    assert report["status"] == "STALE_SOURCE_DATE"
    assert report["source_date_matches_schedule"] is False
    assert report["date_matched_future_games"] == 0
    assert report["matched_games"] == 0
    assert report["betting_status"] == "NO_BET"
