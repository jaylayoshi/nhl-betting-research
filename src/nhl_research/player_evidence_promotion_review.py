"""Create a human-review-only promotion shortlist from validated player evidence."""
from __future__ import annotations
import argparse, csv, json
from pathlib import Path
from typing import Any
from nhl_research.player_source_evidence import SOURCE_FIELDS, OUTPUT_FIELDS
from nhl_research.player_evidence_ledger import REQUIRED_FIELDS

def _read(path):
    with Path(path).open(newline="", encoding="utf-8") as f:
        reader=csv.DictReader(f)
        return list(reader.fieldnames or []), [{k:(v or "").strip() for k,v in r.items()} for r in reader]

def build_player_evidence_promotion_review(validated_csv, source_approved_csv, ledger_csv, review_csv, report_json):
    vf, rows = _read(validated_csv)
    if tuple(vf) != SOURCE_FIELDS: raise ValueError("Validated submission schema/column order is invalid.")
    af, approved_rows = _read(source_approved_csv)
    if tuple(af) != OUTPUT_FIELDS: raise ValueError("Source-approved staging schema/column order is invalid.")
    lf, ledger = _read(ledger_csv)
    if tuple(lf) != REQUIRED_FIELDS: raise ValueError("Permanent evidence ledger schema/column order is invalid.")
    existing={r["source_record_id"] for r in ledger}
    approved={}
    for r in approved_rows:
        rid=r["source_record_id"]
        if not rid or rid in approved: raise ValueError("Source-approved staging contains blank or duplicate source_record_id.")
        approved[rid]=r
    seen=set(); shortlist=[]; dispositions=[]
    counts={"eligible_for_human_review":0,"held_unverified":0,"held_non_official":0,"held_not_latest_or_source_gate":0,"held_already_in_ledger":0}
    for n,r in enumerate(rows,start=2):
        rid=r["source_record_id"]
        if not rid or rid in seen: raise ValueError(f"Validated submission row {n}: source_record_id must be nonblank and unique.")
        seen.add(rid)
        if rid in existing: disposition="HELD_ALREADY_IN_LEDGER"
        elif r["source_review_status"].upper()!="VERIFIED": disposition="HELD_UNVERIFIED"
        elif r["source_type"].upper() not in {"OFFICIAL_NHL","OFFICIAL_TEAM"}: disposition="HELD_NON_OFFICIAL"
        elif rid not in approved: disposition="HELD_NOT_LATEST_OR_SOURCE_GATE"
        else:
            a=approved[rid]
            if a["game_id"]!=r["game_id"] or str(a["player_id"])!=r["player_id"] or a["observed_at_utc"]!=r["observed_at_utc"]:
                raise ValueError(f"Source-approved identity mismatch for source_record_id {rid}.")
            disposition="ELIGIBLE_FOR_HUMAN_REVIEW"
            shortlist.append({f:r.get(f,"") for f in REQUIRED_FIELDS})
        key={"HELD_ALREADY_IN_LEDGER":"held_already_in_ledger","HELD_UNVERIFIED":"held_unverified","HELD_NON_OFFICIAL":"held_non_official","HELD_NOT_LATEST_OR_SOURCE_GATE":"held_not_latest_or_source_gate","ELIGIBLE_FOR_HUMAN_REVIEW":"eligible_for_human_review"}[disposition]
        counts[key]+=1
        dispositions.append({"source_record_id":rid,"game_id":r["game_id"],"player_id":r["player_id"],"player_name":r["player_name"],"disposition":disposition})
    out=Path(review_csv); out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=REQUIRED_FIELDS); w.writeheader(); w.writerows(shortlist)
    report={"validated_submission_rows":len(rows),**counts,"permanent_ledger_rows_before":len(ledger),"permanent_ledger_rows_after":len(ledger),"permanent_ledger_modified":False,"status":"NO_PROMOTION_CANDIDATES" if not shortlist else "HUMAN_REVIEW_REQUIRED","betting_status":"NO_BET","dispositions":dispositions,"limitations":["This is a human-review shortlist only; the permanent ledger is never modified.","Eligibility requires VERIFIED review status, an official NHL/team source, and inclusion in the production source-gate-approved latest-observation output.","Human review and deliberate action are still required before any ledger update.","Reviewer fields and source classifications are human attestations; source content and reviewer identity are not independently authenticated.","Projected/expected claims are not proof of participation or a confirmed starting goalie.","Append-only and production source-evidence audits remain mandatory after any human-approved ledger update.","No predictions or betting authorization are produced; status remains NO_BET."]}
    rp=Path(report_json); rp.parent.mkdir(parents=True,exist_ok=True); rp.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    return report

def main():
    p=argparse.ArgumentParser(description="Build a human-review-only evidence promotion shortlist.")
    p.add_argument("--validated",required=True); p.add_argument("--source-approved",required=True); p.add_argument("--ledger",required=True)
    p.add_argument("--output",default="data/processed/player_evidence_promotion_review.csv"); p.add_argument("--report",default="data/processed/player_evidence_promotion_review_report.json")
    a=p.parse_args(); r=build_player_evidence_promotion_review(a.validated,a.source_approved,a.ledger,a.output,a.report)
    for k in ("validated_submission_rows","eligible_for_human_review","held_unverified","held_non_official","held_not_latest_or_source_gate","held_already_in_ledger","permanent_ledger_modified","status","betting_status"): print(f"{k}: {r[k]}")
    return 0
if __name__=="__main__": raise SystemExit(main())
