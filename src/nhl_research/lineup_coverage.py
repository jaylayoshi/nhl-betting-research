"""Audit game-day player evidence coverage without inferring full lineup completeness."""
from __future__ import annotations
import argparse, csv, json
from pathlib import Path
from typing import Any

SCHEDULE_FIELDS=("game_id","game_date","event_start_utc","home_team_abbrev","away_team_abbrev")
PLAYER_FIELDS=("game_id","game_date","team_abbrev","opponent_abbrev","player_id","player_name","position_group","participation_status","source_evidence_type","source_record_id")
OUTPUT_FIELDS=("game_id","game_date","event_start_utc","team_abbrev","opponent_abbrev","player_observation_rows","confirmed_skater_rows","expected_skater_rows","questionable_skater_rows","out_skater_rows","confirmed_goalie_start_rows","expected_goalie_start_rows","questionable_goalie_rows","out_goalie_rows","skater_lineup_coverage_status","goalie_start_coverage_status","has_any_confirmed_player_evidence")

def _read(path, required, label):
    source=Path(path)
    if not source.is_file(): raise FileNotFoundError(f"{label} CSV not found: {source}")
    with source.open("r",newline="",encoding="utf-8") as h:
        reader=csv.DictReader(h)
        missing=sorted(set(required)-set(reader.fieldnames or []))
        if missing: raise ValueError(f"{label} CSV is missing required columns: "+", ".join(missing))
        return [{f:(r.get(f) or "").strip() for f in required} for r in reader]

def audit_lineup_coverage(schedule_csv, approved_players_csv, output_csv, report_json):
    schedule=_read(schedule_csv,SCHEDULE_FIELDS,"Schedule")
    players=_read(approved_players_csv,PLAYER_FIELDS,"Approved player evidence")
    games={}
    for n,r in enumerate(schedule,2):
        if not all(r.values()): raise ValueError(f"Schedule row {n}: required identity fields must be populated.")
        if r["game_id"] in games: raise ValueError(f"Schedule row {n}: duplicate game_id.")
        if r["home_team_abbrev"].upper()==r["away_team_abbrev"].upper(): raise ValueError(f"Schedule row {n}: home and away teams must differ.")
        games[r["game_id"]]=r
    seen=set(); agg={}; unmatched_schedule_rows=0
    for n,r in enumerate(players,2):
        if not all(r.values()): raise ValueError(f"Approved player row {n}: required fields must be populated.")
        g=games.get(r["game_id"])
        if g is None:
            # Historical approved evidence is retained in the source ledger. It is
            # outside this capture's schedule window, not a current lineup row.
            unmatched_schedule_rows+=1
            continue
        if r["game_date"]!=g["game_date"]: raise ValueError(f"Approved player row {n}: game_date does not match schedule.")
        home,away=g["home_team_abbrev"].upper(),g["away_team_abbrev"].upper()
        team,opp=r["team_abbrev"].upper(),r["opponent_abbrev"].upper()
        if {team,opp}!={home,away} or team==opp: raise ValueError(f"Approved player row {n}: team pair does not match schedule.")
        if r["position_group"] not in {"skaters","goalies"}: raise ValueError(f"Approved player row {n}: invalid position_group.")
        if r["participation_status"] not in {"CONFIRMED","EXPECTED","QUESTIONABLE","OUT"}: raise ValueError(f"Approved player row {n}: invalid participation_status.")
        key=(r["game_id"],r["player_id"])
        if key in seen: raise ValueError(f"Approved player row {n}: duplicate game/player key.")
        seen.add(key)
        b=agg.setdefault((r["game_id"],team),{f:0 for f in OUTPUT_FIELDS if f.endswith("_rows")})
        b["player_observation_rows"]+=1
        p="skater" if r["position_group"]=="skaters" else "goalie"
        f=({"CONFIRMED":"confirmed_skater_rows","EXPECTED":"expected_skater_rows","QUESTIONABLE":"questionable_skater_rows","OUT":"out_skater_rows"} if p=="skater" else {"CONFIRMED":"confirmed_goalie_start_rows","EXPECTED":"expected_goalie_start_rows","QUESTIONABLE":"questionable_goalie_rows","OUT":"out_goalie_rows"})[r["participation_status"]]
        b[f]+=1
    output=[]
    for gid,g in sorted(games.items(),key=lambda x:(x[1]["game_date"],x[0])):
        home,away=g["home_team_abbrev"].upper(),g["away_team_abbrev"].upper()
        for team,opp in ((home,away),(away,home)):
            counts=agg.get((gid,team),{f:0 for f in OUTPUT_FIELDS if f.endswith("_rows")})
            if counts["confirmed_skater_rows"]: ss="CONFIRMED_PARTIAL"
            elif counts["expected_skater_rows"]: ss="PROJECTED_ONLY"
            elif counts["questionable_skater_rows"]: ss="QUESTIONABLE_ONLY"
            elif counts["out_skater_rows"]: ss="STATUS_ONLY"
            else: ss="NO_PLAYER_EVIDENCE"
            if counts["confirmed_goalie_start_rows"]: gs="CONFIRMED_START"
            elif counts["expected_goalie_start_rows"]: gs="EXPECTED_START"
            elif counts["questionable_goalie_rows"]: gs="QUESTIONABLE"
            elif counts["out_goalie_rows"]: gs="STATUS_ONLY"
            else: gs="NO_GOALIE_EVIDENCE"
            output.append({"game_id":gid,"game_date":g["game_date"],"event_start_utc":g["event_start_utc"],"team_abbrev":team,"opponent_abbrev":opp,**counts,"skater_lineup_coverage_status":ss,"goalie_start_coverage_status":gs,"has_any_confirmed_player_evidence":str(bool(counts["confirmed_skater_rows"] or counts["confirmed_goalie_start_rows"])).lower()})
    path=Path(output_csv); path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",newline="",encoding="utf-8") as h:
        w=csv.DictWriter(h,fieldnames=OUTPUT_FIELDS); w.writeheader(); w.writerows(output)
    bygame={}
    for r in output: bygame.setdefault(r["game_id"],[]).append(r)
    report={"scheduled_games":len(games),"team_game_rows":len(output),"approved_player_observation_rows":len(players),
      "matched_current_schedule_player_rows":len(players)-unmatched_schedule_rows,
      "approved_rows_outside_captured_schedule":unmatched_schedule_rows,
      "games_with_any_confirmed_skater_evidence":sum(any(x["skater_lineup_coverage_status"]=="CONFIRMED_PARTIAL" for x in rs) for rs in bygame.values()),
      "games_with_both_teams_confirmed_skater_evidence":sum(len(rs)==2 and all(x["skater_lineup_coverage_status"]=="CONFIRMED_PARTIAL" for x in rs) for rs in bygame.values()),
      "games_with_no_skater_evidence_for_either_team":sum(all(x["skater_lineup_coverage_status"]=="NO_PLAYER_EVIDENCE" for x in rs) for rs in bygame.values()),
      "team_rows_with_confirmed_starting_goalie":sum(x["confirmed_goalie_start_rows"]>0 for x in output),
      "team_rows_with_no_goalie_evidence":sum(x["goalie_start_coverage_status"]=="NO_GOALIE_EVIDENCE" for x in output),
      "status":"LINEUP_COVERAGE_AUDITED" if players else "NO_PLAYER_EVIDENCE","betting_status":"NO_BET",
      "limitations":["CONFIRMED_PARTIAL is partial evidence, not a complete dressed roster.","Confirmed goalies are counted separately and are not skater/SOG candidates.","Missing evidence is unknown, not OUT.","Only approved ledger rows and captured schedule are evaluated; sources are not fetched or semantically authenticated.","No predictions, probabilities, expected value, or betting recommendations are generated."]}
    rp=Path(report_json); rp.parent.mkdir(parents=True,exist_ok=True); rp.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    return report

def main():
    p=argparse.ArgumentParser(description="Audit prospective NHL game-day lineup evidence coverage.")
    p.add_argument("--schedule",required=True); p.add_argument("--players",required=True); p.add_argument("--output",required=True); p.add_argument("--report",required=True)
    a=p.parse_args(); r=audit_lineup_coverage(a.schedule,a.players,a.output,a.report)
    print("Prospective NHL lineup coverage audit complete.")
    for k in ("scheduled_games","team_game_rows","approved_player_observation_rows","games_with_any_confirmed_skater_evidence","games_with_both_teams_confirmed_skater_evidence","games_with_no_skater_evidence_for_either_team","team_rows_with_confirmed_starting_goalie","team_rows_with_no_goalie_evidence","status","betting_status"): print(f"{k}: {r[k]}")
    print("No predictions or betting recommendations were generated.")
if __name__=="__main__": main()
