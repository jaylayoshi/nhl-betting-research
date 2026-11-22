import csv
import json

from nhl_research.projected_lineup_identity import resolve_projected_lineup_identities


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


CANDIDATE_FIELDS = [
    "captured_at_utc", "article_published_date", "event_start_utc",
    "game_date", "game_id", "team_abbrev", "opponent_abbrev",
    "player_id", "player_name", "position_group", "participation_status",
    "source_evidence_type", "source_publisher", "source_url",
    "source_record_id", "source_excerpt", "identity_resolution_status",
]
ROSTER_FIELDS = [
    "captured_at_utc", "event_start_utc", "game_date", "game_id",
    "player_id", "player_name", "team_id", "team_abbrev", "position_code",
    "sweater_number", "source_url", "source_record_id",
]


def _candidate(name="Alex Killorn", team="ANA", game="2026020001"):
    return {
        "captured_at_utc": "2026-11-22T00:00:00Z",
        "article_published_date": "November 21, 2026",
        "event_start_utc": "2026-11-22T02:00:00Z",
        "game_date": "2026-11-21", "game_id": game, "team_abbrev": team,
        "opponent_abbrev": "UTA", "player_id": "", "player_name": name,
        "position_group": "UNRESOLVED", "participation_status": "EXPECTED",
        "source_evidence_type": "OFFICIAL_PROJECTED_LINEUP",
        "source_publisher": "NHL.com",
        "source_url": "https://www.nhl.com/news/nhl-lineup-projections-2026-27-season",
        "source_record_id": "candidate-" + name, "source_excerpt": name,
        "identity_resolution_status": "PLAYER_ID_NOT_RESOLVED",
    }


def _roster(name="Alex Killorn", player_id="8473986", team="ANA", game="2026020001", position="L"):
    return {
        "captured_at_utc": "2026-11-22T00:01:00Z",
        "event_start_utc": "2026-11-22T02:00:00Z",
        "game_date": "2026-11-21", "game_id": game, "player_id": player_id,
        "player_name": name, "team_id": "24", "team_abbrev": team,
        "position_code": position, "sweater_number": "17",
        "source_url": f"https://api-web.nhle.com/v1/gamecenter/{game}/play-by-play",
        "source_record_id": f"{game}:{player_id}:snapshot",
    }


def test_exact_game_team_name_match_resolves_id_but_preserves_expected(tmp_path):
    candidates, roster = tmp_path / "candidates.csv", tmp_path / "roster.csv"
    output, report_path = tmp_path / "resolved.csv", tmp_path / "report.json"
    _write(candidates, CANDIDATE_FIELDS, [_candidate()])
    _write(roster, ROSTER_FIELDS, [_roster()])
    report = resolve_projected_lineup_identities(candidates, roster, output, report_path)
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert report["exact_identity_matches"] == 1
    assert rows[0]["player_id"] == "8473986"
    assert rows[0]["position_group"] == "skaters"
    assert rows[0]["identity_resolution_status"] == "EXACT_GAME_TEAM_NAME_MATCH"
    assert rows[0]["participation_status"] == "EXPECTED"
    saved = json.loads(report_path.read_text())
    assert saved["confirmed_rows"] == 0
    assert saved["permanent_ledger_modified"] is False
    assert saved["betting_status"] == "NO_BET"


def test_does_not_match_same_name_from_another_game_or_team(tmp_path):
    candidates, roster = tmp_path / "candidates.csv", tmp_path / "roster.csv"
    output = tmp_path / "resolved.csv"
    _write(candidates, CANDIDATE_FIELDS, [_candidate()])
    _write(roster, ROSTER_FIELDS, [_roster(game="2026020002")])
    report = resolve_projected_lineup_identities(candidates, roster, output, tmp_path / "report.json")
    assert report["exact_identity_matches"] == 0
    with output.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["player_id"] == ""
    assert row["identity_resolution_status"] == "NO_ROSTER_OBSERVATION_FOR_GAME"


def test_ambiguous_duplicate_exact_roster_rows_are_not_resolved(tmp_path):
    candidates, roster = tmp_path / "candidates.csv", tmp_path / "roster.csv"
    output = tmp_path / "resolved.csv"
    _write(candidates, CANDIDATE_FIELDS, [_candidate()])
    _write(roster, ROSTER_FIELDS, [_roster(), _roster(player_id="8473987")])
    report = resolve_projected_lineup_identities(candidates, roster, output, tmp_path / "report.json")
    assert report["ambiguous_matches"] == 1
    with output.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["player_id"] == ""
    assert row["identity_resolution_status"] == "AMBIGUOUS_MULTIPLE_ROSTER_MATCHES"


def test_goalie_position_is_resolved_without_confirming_start(tmp_path):
    candidates, roster = tmp_path / "candidates.csv", tmp_path / "roster.csv"
    output = tmp_path / "resolved.csv"
    _write(candidates, CANDIDATE_FIELDS, [_candidate("Lukas Dostal")])
    _write(roster, ROSTER_FIELDS, [_roster("Lukas Dostal", "8478024", position="G")])
    resolve_projected_lineup_identities(candidates, roster, output, tmp_path / "report.json")
    with output.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["player_id"] == "8478024"
    assert row["position_group"] == "goalies"
    assert row["participation_status"] == "EXPECTED"


def test_refuses_to_resolve_non_expected_candidate(tmp_path):
    candidates, roster = tmp_path / "candidates.csv", tmp_path / "roster.csv"
    output = tmp_path / "resolved.csv"
    bad = _candidate()
    bad["participation_status"] = "CONFIRMED_DRESSED"
    _write(candidates, CANDIDATE_FIELDS, [bad])
    _write(roster, ROSTER_FIELDS, [_roster()])
    import pytest
    with pytest.raises(ValueError, match="not EXPECTED"):
        resolve_projected_lineup_identities(candidates, roster, output, tmp_path / "report.json")
