"""Capture official NHL.com article body blocks and explicit publication metadata for review only."""
from __future__ import annotations
import argparse, csv, hashlib, json
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
import requests

FIELDS = ("captured_at_utc", "article_url", "article_title", "source_publisher",
          "published_at_utc", "publication_metadata_source", "publication_time_status",
          "block_type", "section_heading", "block_index", "body_text", "source_record_id", "review_status")

def _official_url(url: str) -> bool:
    p=urlsplit(url); host=(p.hostname or "").lower()
    return p.scheme=="https" and (host=="nhl.com" or host.endswith(".nhl.com"))

class _ArticleParser(HTMLParser):
    BLOCK_TAGS={"h1","h2","h3","p","li"}
    EXCLUDED_TAGS={"nav","footer","aside","script","style","noscript","svg"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks=[]; self.active=None; self.suppressed_depth=0; self.publication_values=[]
        self.jsonld_scripts=[]; self.jsonld_active=False; self.jsonld_parts=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        key=(a.get("property") or a.get("name") or a.get("itemprop") or "").casefold()
        value=a.get("content") or ""
        if key in {"article:published_time","datepublished","pubdate","date"} and value:
            self.publication_values.append((value.strip(),key))
        if tag=="script" and "ld+json" in a.get("type","").casefold():
            self.jsonld_active=True; self.jsonld_parts=[]
        if tag=="time" and a.get("itemprop","").casefold()=="datepublished" and a.get("datetime"):
            self.publication_values.append((a["datetime"].strip(),"time[itemprop=datePublished]"))
        if self.suppressed_depth:
            self.suppressed_depth+=1; return
        if tag in self.EXCLUDED_TAGS:
            self.suppressed_depth=1; self.active=None; return
        if tag in self.BLOCK_TAGS and self.active is None:
            self.active={"tag":tag,"parts":[]}
    def handle_startendtag(self,tag,attrs): pass
    def handle_data(self,data):
        if self.jsonld_active: self.jsonld_parts.append(data)
        if self.suppressed_depth==0 and self.active is not None: self.active["parts"].append(data)
    def handle_endtag(self,tag):
        if tag=="script" and self.jsonld_active:
            self.jsonld_scripts.append("".join(self.jsonld_parts))
            self.jsonld_active=False; self.jsonld_parts=[]
        if self.suppressed_depth:
            self.suppressed_depth-=1; return
        if self.active is not None and tag==self.active["tag"]:
            value=" ".join(" ".join(self.active["parts"]).split())
            if value: self.blocks.append((tag,value))
            self.active=None

def _parse_timestamp(value):
    try: dt=datetime.fromisoformat(value.strip().replace("Z","+00:00"))
    except (ValueError,TypeError,AttributeError): return None
    if dt.tzinfo is None or dt.utcoffset() is None: return None
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00","Z")

def _jsonld_publication_values(value):
    """Yield explicit datePublished values from official-page JSON-LD objects."""
    if isinstance(value,dict):
        for key,item in value.items():
            if key.casefold()=="datepublished" and isinstance(item,str) and item.strip():
                yield item.strip()
            else:
                yield from _jsonld_publication_values(item)
    elif isinstance(value,list):
        for item in value:
            yield from _jsonld_publication_values(item)

def extract_article_metadata(html_text):
    p=_ArticleParser(); p.feed(html_text)
    # Prefer explicit page metadata; JSON-LD datePublished is also a page metadata source.
    values=sorted(p.publication_values,key=lambda x:0 if x[1]=="article:published_time" else 1)
    for raw,source in values:
        parsed=_parse_timestamp(raw)
        if parsed: return parsed,source,"VERIFIED_OFFICIAL_PAGE_METADATA"
    for script in p.jsonld_scripts:
        try: data=json.loads(script)
        except (ValueError,TypeError): continue
        for raw in _jsonld_publication_values(data):
            parsed=_parse_timestamp(raw)
            if parsed: return parsed,"JSON_LD_datePublished","VERIFIED_OFFICIAL_PAGE_METADATA"
    if values or p.jsonld_scripts: return "","","PUBLICATION_TIME_INVALID"
    return "","","PUBLICATION_TIME_UNKNOWN"

def extract_article_blocks(html_text):
    p=_ArticleParser(); p.feed(html_text); return p.blocks

def capture_articles(news_csv,output_csv,report_json,*,captured_at_utc=None,session=None):
    captured=captured_at_utc or datetime.now(timezone.utc).isoformat().replace("+00:00","Z")
    parsed=_parse_timestamp(captured)
    if not parsed or parsed!=captured.replace("+00:00","Z"):
        # Accept explicit UTC timestamps only.
        raw=datetime.fromisoformat(captured.replace("Z","+00:00"))
        if raw.tzinfo is None or raw.utcoffset() is None or raw.utcoffset().total_seconds()!=0:
            raise ValueError("captured_at_utc must explicitly use UTC.")
    client=session or requests.Session(); rows=[]; failures=[]
    with Path(news_csv).open(newline="",encoding="utf-8") as f: articles=list(csv.DictReader(f))
    for article in articles:
        url=article.get("article_url","").strip(); title=article.get("article_title","").strip()
        if not _official_url(url):
            failures.append({"article_url":url,"reason":"NON_OFFICIAL_ARTICLE_URL"}); continue
        try:
            response=client.get(url,timeout=25,headers={"User-Agent":"nhl-betting-research/0.1 (+research)"})
            response.raise_for_status()
            if "text/html" not in response.headers.get("Content-Type","").casefold(): raise ValueError("ARTICLE_RESPONSE_NOT_HTML")
            if not _official_url(response.url): raise ValueError("ARTICLE_REDIRECTED_OUTSIDE_NHL")
            published,source,pub_status=extract_article_metadata(response.text)
            blocks=extract_article_blocks(response.text); heading=""; index=0
            for tag,body in blocks:
                if tag in {"h1","h2","h3"}: heading=body
                if tag not in {"p","li"}: continue
                index+=1
                digest=hashlib.sha256(f"{captured}|{url}|{tag}|{index}|{body}".encode("utf-8")).hexdigest()
                rows.append({"captured_at_utc":captured,"article_url":url,"article_title":title,
                    "source_publisher":"NHL.com","published_at_utc":published,
                    "publication_metadata_source":source,"publication_time_status":pub_status,
                    "block_type":"PARAGRAPH" if tag=="p" else "LIST_ITEM","section_heading":heading,
                    "block_index":str(index),"body_text":body,"source_record_id":digest,"review_status":"UNREVIEWED"})
        except (requests.RequestException,ValueError) as exc:
            failures.append({"article_url":url,"reason":str(exc)[:300]})
    out=Path(output_csv); out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=FIELDS); w.writeheader(); w.writerows(rows)
    verified=len({r["article_url"] for r in rows if r["publication_time_status"]=="VERIFIED_OFFICIAL_PAGE_METADATA"})
    unknown=len({r["article_url"] for r in rows if r["publication_time_status"]!="VERIFIED_OFFICIAL_PAGE_METADATA"})
    report={"captured_at_utc":captured,"input_article_rows":len(articles),"captured_article_blocks":len(rows),
        "articles_with_captured_blocks":len({r["article_url"] for r in rows}),
        "articles_with_verified_publication_time":verified,"articles_with_unknown_or_invalid_publication_time":unknown,
        "article_fetch_failures":len(failures),"failures":failures,"all_blocks_unreviewed":True,
        "player_claims_generated":0,"player_ids_assigned":0,"permanent_ledger_modified":False,
        "betting_status":"NO_BET","status":"ARTICLE_BLOCKS_CAPTURED" if rows else "NO_ARTICLE_BLOCKS_CAPTURED",
        "limitations":["Visible headings, paragraphs, and list items are captured outside obvious site chrome.",
        "Captured article text is unreviewed source material, not a verified player, team, game, injury, scratch, participation, or goalie-start claim.",
        "Publication timestamps are accepted only from explicit official-page metadata; capture time, URL, title, and schedule time are never substitutes.",
        "Missing or invalid publication metadata remains PUBLICATION_TIME_UNKNOWN or PUBLICATION_TIME_INVALID; timestamps do not establish claim validity or player status.",
        "No player identity resolution, schedule matching, evidence promotion, or betting eligibility changes occur.",
        "A failed article fetch is retained in the report and does not invalidate other captured articles."]}
    rp=Path(report_json); rp.parent.mkdir(parents=True,exist_ok=True); rp.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    return report

def main():
    p=argparse.ArgumentParser(description="Capture official NHL.com article text and publication metadata for review.")
    p.add_argument("--input",default="data/processed/nhl_official_lineup_news.csv")
    p.add_argument("--output",default="data/processed/nhl_official_lineup_article_blocks.csv")
    p.add_argument("--report",default="data/processed/nhl_official_lineup_article_blocks_report.json")
    a=p.parse_args(); r=capture_articles(a.input,a.output,a.report)
    for k in ("input_article_rows","captured_article_blocks","articles_with_verified_publication_time",
              "articles_with_unknown_or_invalid_publication_time","article_fetch_failures","status","betting_status"):
        print(f"{k}: {r[k]}")
    print("All article blocks remain UNREVIEWED; no player claims were generated.")
    return 0
if __name__=="__main__": raise SystemExit(main())
