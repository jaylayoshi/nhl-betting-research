# Official NHL.com lineup-news discovery

The lineup monitor polls the official NHL.com news index and stages links whose
visible anchor titles match lineup, starting-goalie, status-report, scratch,
injury, availability, or return-to-lineup terms.

Outputs:

- `nhl_official_lineup_news.csv`
- `nhl_official_lineup_news_report.json`
- `nhl_official_lineup_article_blocks.csv`
- `nhl_official_lineup_article_blocks_report.json`

## Interpretation and safeguards

The discovery queue records the exact NHL.com article URL, visible title,
capture time, and a stable record hash. It does not infer player identity or
convert headline wording into player-level claims.

The article capture stage fetches discovered official NHL.com pages and stores
visible headings, paragraphs, and list items as separate source-text blocks.
Each block includes its article URL, title, section heading, capture timestamp,
and stable record ID. Blocks are all `UNREVIEWED`.

Article body capture is deliberately not semantic claim extraction. It does not
identify players, assign game/team/player IDs, label injuries or scratches,
confirm dressing/participation, or confirm a starting goalie. It does not
modify the permanent evidence ledger, prospective slate, or betting eligibility.
An individual fetch failure is recorded while other article captures continue.

Any future claim extraction must preserve the exact quoted source text and
context, distinguish projected from confirmed language, resolve exact player
and game identity, and remain subject to the existing human-reviewed
`player_source_evidence` gate. Starting-goalie confirmation remains separate
from a goalie merely appearing in an article or roster list.

NHL.com page structure and article wording can change. Both collectors fail
closed on non-HTML responses and redirects outside NHL.com. Zero discoveries
or failed article fetches are reported rather than interpreted as zero lineup
news or as evidence that a player is unavailable.
