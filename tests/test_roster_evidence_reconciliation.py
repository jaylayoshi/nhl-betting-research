import csv
import json

import pytest

from nhl_research.roster_evidence_reconciliation import reconcile_roster_evidence


def _csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _fixtures(tmp_path, roster_ids="[101,202]", roster_status="AVAILABLE",
              evidence_team="VAN", evidence_id="101", evidence_time="2026-11-21T12:00:00Z",
              opposing_ids="[303]"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    schedule = tmp_path / "schedule.csv"
    _csv(schedule, ["game_id","game_date","event_start_utc","home_team_abbrev","away_team_abbrev"], [{
        "game_id":"2026020301","game_date":"2026-11-21","event_start_utc":"2026-11-21T23:00:00Z",
        "home_team_abbrev":"VAN","away_team_abbrev":"EDM",
    }])
    history = tmp_path / "history.csv"
    _csv(history, ["captured_at_utc","game_id","game_date","event_start_utc","team_abbrev",
                   "opponent_abbrev","roster_spots_status","listed_player_count","listed_player_ids_json","listed_player_details_json","snapshot_id"], [
        {"captured_at_utc":"2026-11-21T13:00:00Z","game_id":"2026020301","game_date":"2026-11-21",
         "event_start_utc":"2026-11-21T23:00:00Z","team_abbrev":"VAN","opponent_abbrev":"EDM",
         "roster_spots_status":roster_status,"listed_player_count":str(len(json.loads(roster_ids))),
         "listed_player_ids_json":roster_ids,
         "listed_player_details_json":json.dumps([
             {"player_id":pid,"player_name":"Test Player" if pid==101 else "Other Player",
              "team_id":23,"position_code":"C" if pid==101 else "D","sweater_number":10}
             for pid in json.loads(roster_ids)] if roster_status=="AVAILABLE" else []),"snapshot_id":"1"},
        {"captured_at_utc":"2026-11-21T13:00:00Z","game_id":"2026020301","game_date":"2026-11-21",
         "event_start_utc":"2026-11-21T23:00:00Z","team_abbrev":"EDM","opponent_abbrev":"VAN",
         "roster_spots_status":"AVAILABLE","listed_player_count":str(len(json.loads(opposing_ids))),
         "listed_player_ids_json":opposing_ids,
         "listed_player_details_json":json.dumps([
             {"player_id":pid,"player_name":"Opponent Player","team_id":22,"position_code":"G","sweater_number":30}
             for pid in json.loads(opposing_ids)]),"snapshot_id":"2"},
    ])
    evidence = tmp_path / "evidence.csv"
    _csv(evidence, ["observed_at_utc","game_id","game_date","event_start_utc","team_abbrev",
                    "opponent_abbrev","player_id","player_name","position_group","participation_status",
                    "source_evidence_type","source_record_id"], [{
        "observed_at_utc":evidence_time,"game_id":"2026020301","game_date":"2026-11-21",
        "event_start_utc":"2026-11-21T23:00:00Z","team_abbrev":evidence_team,
        "opponent_abbrev":"EDM" if evidence_team=="VAN" else "VAN",
        "player_id":evidence_id,"player_name":"Test Player","position_group":"skaters",
        "participation_status":"EXPECTED","source_evidence_type":"OFFICIAL_GAME_PREVIEW","source_record_id":"e1",
    }])
    return schedule, history, evidence


def _run(tmp_path, **kwargs):
    schedule, history, evidence = _fixtures(tmp_path, **kwargs)
    return reconcile_roster_evidence(schedule, history, evidence, tmp_path/"out.csv", tmp_path/"report.json")


def test_matching_identity_but_roster_capture_after_evidence_is_flagged(tmp_path):
    report = _run(tmp_path)
    assert report["status_counts"]["MATCHED_ROSTER_CAPTURED_AFTER_EVIDENCE"] == 1
    with (tmp_path/"out.csv").open(newline="", encoding="utf-8") as handle:
        rows=list(csv.DictReader(handle))
    matched=next(r for r in rows if r["player_id"]=="101")
    assert matched["participation_status"] == "EXPECTED"
    assert matched["participation_confirmation"] == "NOT_ESTABLISHED"
    assert matched["identity_consistency_only"] == "YES"
    assert matched["roster_player_name"] == "Test Player"
    assert matched["roster_position_code"] == "C"
    assert matched["name_consistency_status"] == "MATCH"
    assert matched["position_consistency_status"] == "MATCH"


def test_detects_player_id_listed_for_opposing_team(tmp_path):
    report = _run(tmp_path, roster_ids="[202]", evidence_team="VAN", opposing_ids="[101]")
    assert report["team_mismatch_rows"] == 1


def test_distinguishes_empty_roster_array_from_missing_field(tmp_path):
    report = _run(tmp_path, roster_ids="[]")
    assert report["status_counts"]["NOT_LISTED_IN_EMPTY_SOURCE_LIST"] == 1
    schedule, history, evidence = _fixtures(tmp_path/"other", roster_status="NOT_YET_AVAILABLE")
    report2 = reconcile_roster_evidence(schedule, history, evidence, tmp_path/"other-out.csv", tmp_path/"other-report.json")
    assert report2["status_counts"]["ROSTER_FIELD_NOT_AVAILABLE"] == 1


def test_flags_evidence_player_not_in_nonempty_roster(tmp_path):
    report = _run(tmp_path, roster_ids="[202]")
    assert report["status_counts"]["EVIDENCE_ID_NOT_IN_LATEST_ROSTER"] == 1


def test_roster_only_ids_are_reported_without_participation_claim(tmp_path):
    report = _run(tmp_path, roster_ids="[101,202]")
    assert report["roster_ids_without_evidence_rows"] == 2
    with (tmp_path/"out.csv").open(newline="", encoding="utf-8") as handle:
        rows=list(csv.DictReader(handle))
    roster_only=next(r for r in rows if r["player_id"]=="202")
    assert roster_only["participation_confirmation"] == "NOT_ESTABLISHED"
    assert roster_only["participation_status"] == ""


def test_rejects_wrong_evidence_team_opponent_pair(tmp_path):
    schedule, history, evidence = _fixtures(tmp_path)
    with evidence.open("r", newline="", encoding="utf-8") as handle:
        rows=list(csv.DictReader(handle))
    rows[0]["opponent_abbrev"]="CAR"
    _csv(evidence, list(rows[0]), rows)
    with pytest.raises(ValueError, match="pairing mismatch"):
        reconcile_roster_evidence(schedule, history, evidence, tmp_path/"out.csv", tmp_path/"report.json")


def test_flags_player_name_and_position_family_mismatches(tmp_path):
    schedule, history, evidence = _fixtures(tmp_path)
    with history.open("r", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    details = json.loads(rows[0]["listed_player_details_json"])
    details[0]["player_name"] = "Different Name"
    details[0]["position_code"] = "G"
    rows[0]["listed_player_details_json"] = json.dumps(details)
    _csv(history, list(rows[0]), rows)
    report = reconcile_roster_evidence(schedule, history, evidence, tmp_path/"out.csv", tmp_path/"report.json")
    assert report["player_name_mismatch_rows"] == 1
    assert report["position_group_mismatch_rows"] == 1
    with (tmp_path/"out.csv").open(newline="", encoding="utf-8") as handle:
        matched = next(r for r in csv.DictReader(handle) if r["player_id"] == "101")
    assert matched["name_consistency_status"] == "MISMATCH"
    assert matched["position_consistency_status"] == "MISMATCH"
    assert matched["participation_confirmation"] == "NOT_ESTABLISHED"
