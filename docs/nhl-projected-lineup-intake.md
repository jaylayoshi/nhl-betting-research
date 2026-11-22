# Automated NHL.com projected-lineup intake

The lineup monitor captures the official NHL.com 2026-27 projected-lineups article
as a read-only, timestamped staging feed.

Outputs:

- `nhl_projected_lineup_candidates.csv`
- `nhl_projected_lineup_report.json`

The parser reconciles each article matchup against an exact, future NHL schedule
game using both team abbreviations. It records projected player names only when
the article's team pairing maps to exactly one future schedule row.

## Safety and interpretation

Every parsed player is labeled `EXPECTED` with evidence type
`OFFICIAL_PROJECTED_LINEUP`. The article is a projection, not a final dressed
roster. The collector does not turn projected scratches or injuries into
confirmed OUT statuses.

Player IDs and position groups remain unresolved. The collector deliberately
does not match names to players or make identity assumptions. This feed is
staging-only: it is not written to the permanent append-only player evidence
ledger and is not accepted by the confirmed-skater SOG eligibility gate.

The official NHL gamecenter `rosterSpots` feed remains a separate source-list
observation. It can support identity consistency checks, but does not establish
that a player dressed or is a starting goalie.

If NHL.com changes its article format, or a matchup cannot be mapped exactly
to one future schedule game, the report exposes the unmatched input rather
than guessing. `NO_BET` remains in force.
