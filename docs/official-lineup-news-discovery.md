# Official NHL.com lineup-news discovery

The lineup monitor polls the official NHL.com news index and stages links whose
visible anchor titles match lineup, starting-goalie, status-report, scratch,
injury, availability, or return-to-lineup terms.

Outputs:

- `nhl_official_lineup_news.csv`
- `nhl_official_lineup_news_report.json`

## Interpretation and safeguards

This is a discovery queue, not an evidence or confirmation feed. It records
only the exact NHL.com article URL, visible title, capture time, and a stable
record hash. It does not fetch or interpret article bodies, infer player
identity, or convert headline wording into player-level claims.

Every row is `UNREVIEWED`, has player identity `NOT_ASSESSED`, and
participation `NOT_ESTABLISHED`. No permanent evidence ledger, prospective
slate, or betting eligibility state is changed.

The next stage can inspect article content, identify exact player/game/team
claims, resolve IDs against official NHL identity data, and prepare review
records. Any claim must still pass the existing human-reviewed
`player_source_evidence` gate. Starting-goalie confirmation remains separate
from a goalie merely appearing in an article or roster list.

NHL.com page structure and article wording can change. The collector fails
closed on non-HTML responses and redirects outside NHL.com; zero discoveries
are reported rather than interpreted as zero lineup news.
