import csv,json,pytest
from nhl_research.lineup_coverage import audit_lineup_coverage
SF=["game_id","game_date","event_start_utc","home_team_abbrev","away_team_abbrev"]
PF=["game_id","game_date","team_abbrev","opponent_abbrev","player_id","player_name","position_group","participation_status","source_evidence_type","source_record_id"]
def write(p,fields,rows):
 with p.open("w",newline="",encoding="utf-8") as h: w=csv.DictWriter(h,fieldnames=fields);w.writeheader();w.writerows(rows)
def game(**kw):
 r=dict(game_id="2026020301",game_date="2026-11-21",event_start_utc="2026-11-21T23:00:00Z",home_team_abbrev="VAN",away_team_abbrev="EDM");r.update(kw);return r
def player(**kw):
 r=dict(game_id="2026020301",game_date="2026-11-21",team_abbrev="VAN",opponent_abbrev="EDM",player_id="8470001",player_name="Example Player",position_group="skaters",participation_status="CONFIRMED",source_evidence_type="OFFICIAL_LINEUP_ANNOUNCEMENT",source_record_id="source-1");r.update(kw);return r
def run(tmp_path,games=None,players=None):
 s=tmp_path/"s.csv";p=tmp_path/"p.csv";o=tmp_path/"o.csv";j=tmp_path/"r.json"
 write(s,SF,games if games is not None else [game()]);write(p,PF,players if players is not None else [])
 result=audit_lineup_coverage(s,p,o,j)
 with o.open(newline="",encoding="utf-8") as h: rows=list(csv.DictReader(h))
 return result,rows,json.loads(j.read_text())
def test_empty_ledger_reports_both_teams(tmp_path):
 r,rows,rep=run(tmp_path,players=[])
 assert len(rows)==2 and {x["skater_lineup_coverage_status"] for x in rows}=={"NO_PLAYER_EVIDENCE"}
 assert {x["goalie_start_coverage_status"] for x in rows}=={"NO_GOALIE_EVIDENCE"}
 assert rep["games_with_no_skater_evidence_for_either_team"]==1 and rep["betting_status"]=="NO_BET"
def test_confirmed_skater_is_partial_not_complete(tmp_path):
 _,rows,rep=run(tmp_path,players=[player()])
 v=next(x for x in rows if x["team_abbrev"]=="VAN"); e=next(x for x in rows if x["team_abbrev"]=="EDM")
 assert v["skater_lineup_coverage_status"]=="CONFIRMED_PARTIAL" and e["skater_lineup_coverage_status"]=="NO_PLAYER_EVIDENCE"
 assert rep["games_with_any_confirmed_skater_evidence"]==1 and rep["games_with_both_teams_confirmed_skater_evidence"]==0
def test_projected_is_not_confirmed(tmp_path):
 _,rows,_=run(tmp_path,players=[player(participation_status="EXPECTED")])
 assert next(x for x in rows if x["team_abbrev"]=="VAN")["skater_lineup_coverage_status"]=="PROJECTED_ONLY"
def test_confirmed_goalie_separate_from_skater_coverage(tmp_path):
 g=player(position_group="goalies",source_evidence_type="OFFICIAL_STARTING_GOALIE_ANNOUNCEMENT")
 _,rows,rep=run(tmp_path,players=[g]);v=next(x for x in rows if x["team_abbrev"]=="VAN")
 assert v["skater_lineup_coverage_status"]=="NO_PLAYER_EVIDENCE" and v["goalie_start_coverage_status"]=="CONFIRMED_START"
 assert v["confirmed_goalie_start_rows"]=="1" and rep["team_rows_with_confirmed_starting_goalie"]==1
def test_missing_evidence_not_out(tmp_path):
 _,rows,_=run(tmp_path,players=[])
 assert all(x["out_skater_rows"]=="0" and x["out_goalie_rows"]=="0" for x in rows)
@pytest.mark.parametrize("row,msg",[(player(team_abbrev="BOS"),"team pair does not match"),(player(game_date="2026-11-20"),"game_date does not match"),(player(position_group="coaches"),"invalid position_group"),(player(participation_status="MAYBE"),"invalid participation_status")])
def test_invalid_rows_fail_closed(tmp_path,row,msg):
 with pytest.raises(ValueError,match=msg):run(tmp_path,players=[row])
def test_duplicate_player_key_rejected(tmp_path):
 with pytest.raises(ValueError,match="duplicate game/player key"):run(tmp_path,players=[player(),player(source_record_id="second")])
def test_duplicate_schedule_game_rejected(tmp_path):
 with pytest.raises(ValueError,match="duplicate game_id"):run(tmp_path,games=[game(),game()])
def test_both_teams_partial_confirmation_counted(tmp_path):
 away=player(team_abbrev="EDM",opponent_abbrev="VAN",player_id="8470002",source_record_id="away")
 _,rows,rep=run(tmp_path,players=[player(),away])
 assert len(rows)==2 and rep["games_with_both_teams_confirmed_skater_evidence"]==1


def test_historical_evidence_outside_current_schedule_is_reported_not_counted(tmp_path):
 old=player(game_id="2026020999",game_date="2026-11-20")
 result,rows,report=run(tmp_path,players=[old])
 assert len(rows)==2
 assert report["approved_player_observation_rows"]==1
 assert report["matched_current_schedule_player_rows"]==0
 assert report["approved_rows_outside_captured_schedule"]==1
 assert report["games_with_no_skater_evidence_for_either_team"]==1
 assert result["betting_status"]=="NO_BET"
