# Automated PropLine sportsbook market capture

## Collection

The **PropLine NHL market snapshot** GitHub Actions workflow captures one
read-only bulk snapshot from the authorized PropLine API. It uses the
`PROPLINE_API_KEY` repository secret; never paste the key into source
code, workflow logs, issues, or chat.

The workflow captures the official NHL schedule first, reconciles every
provider event to exactly one NHL game using home team, away team, and exact
UTC start time, and then collects supported player shots-on-goal and goalie
saves quotes.

Only explicitly identified NHL players and conventional sportsbook
Over/Under outcomes with numeric half-point lines, American prices, and
provider timestamps are retained. Pick'em/DFS products and exchanges are
excluded from conventional odds comparisons. Missing IDs, timestamps, lines,
sides, or prices are never repaired by guessing. Threshold-style props are
not treated as equivalent to conventional Over/Under lines.

## Outputs

The workflow uploads a 30-day review artifact containing:

- `prop_line_market_observations.csv` — normalized provider quotes,
  including source quote time and separate local capture time
- `prop_line_collector_report.json` — event, book, and exclusion counts
- `prop_line_market_odds_audited.csv` — existing market-ledger audit
  with decimal odds, raw implied probability, and no-vig probability for exact
  two-way pairs
- `prop_line_market_odds_audit_report.json` — audit and pair counts
- canonical NHL schedule CSV and report used for event reconciliation

The artifact is for the user's private internal research. The repository is
private. Do not publish, export, resell, sublicense, or share the collected
odds corpus with third parties. PropLine's terms permit internal model and tool
use but prohibit bulk redistribution. Recheck the provider terms when its
coverage or plans change.

## Timestamp and identity rules

- `observed_at_utc` is the provider's quote timestamp
  (`book_updated_at`, `last_change_at`, or the bookmaker
  market's `last_update` when the quote has no outcome-level time).
- `captured_at_utc` records when this workflow received the response;
  it is never substituted for the provider quote time.
- Provider event IDs are retained separately from canonical NHL `game_id`.
- Only numeric `nhl:<id>` player identifiers are accepted; missing
  identifiers are excluded, never matched by display name.
- A later capture is a new observation. Prior snapshots must never be edited
  to reflect a changed price.
- Quotes at or after scheduled game start are excluded from pregame research.

## Limits

A successful snapshot is not historical odds, closing-line evidence, or proof
of a profitable edge. Incomplete two-way markets retain raw implied
probabilities but have no no-vig probability. Model comparison is a separate
step and requires eligible predictions timestamped before the market quote.

The collector does not place bets or generate picks. The default remains
`NO_BET` until strict out-of-sample validation and prospective
market/closing-line evidence justify any change.
