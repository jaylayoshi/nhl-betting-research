# Automated PropLine sportsbook market capture

## Automated schedule and access

The **PropLine NHL market snapshot** GitHub Actions workflow now runs daily at
13:17 UTC, after the daily NHL archive/model workflow scheduled for 12:17 UTC.
It can also be started manually for a diagnostic capture.

The workflow uses the \x60PROPLINE_API_KEY\x60 repository secret and makes one
read-only bulk API request per run. Never paste the key into source code,
workflow logs, issues, or chat. The provider's free tier currently allows
1,000 requests/day; the scheduled workflow uses only one request per day,
excluding deliberate manual diagnostics.

## Collection and identity

The workflow captures the official NHL schedule, reconciles every provider
event to exactly one NHL game using exact home team, away team, and UTC start
time, and collects supported player shots-on-goal and goalie-saves quotes.

Only explicitly identified NHL players and conventional sportsbook
Over/Under outcomes with numeric half-point lines, American prices, and
provider timestamps are retained. Pick'em/DFS products and exchanges are
excluded from conventional odds comparisons. Missing IDs, timestamps, lines,
sides, or prices are never repaired by guessing. Threshold-style props are
not treated as equivalent to conventional Over/Under lines.

## Timestamp rules

- \x60observed_at_utc\x60 is the provider's quote timestamp
  (\x60book_updated_at\x60, \x60last_change_at\x60, or the bookmaker
  market's \x60last_update\x60 when the quote has no outcome-level time).
- \x60captured_at_utc\x60 records when this workflow received the response;
  it is never substituted for the provider quote time.
- Provider event IDs are retained separately from canonical NHL \x60game_id\x60.
- Only numeric \x60nhl:<id>\x60 player identifiers are accepted; missing
  identifiers are excluded, never matched by display name.
- Quotes at or after scheduled game start are excluded from pregame research.
- A later capture is a new observation. Prior snapshots must never be edited
  to reflect a changed price.

## Permanent private archive

Every successful capture, including a capture with zero eligible quote rows,
is written to the private append-only directory
\x60archive/market/prop_line/YYYY/MM/DD/\x60. Each capture has:

- the original normalized observation CSV, including source quote times,
  prices, player/game identity, and provider record IDs
- a JSON manifest with capture time, row counts, provider reconciliation
  counts, and a SHA-256 digest of the CSV

The archive writer refuses to overwrite a prior capture. An exact replay is
idempotent; a conflicting capture at the same timestamp fails closed. The
workflow independently audits every manifest and CSV hash, commits new
archive files to the private repository, then verifies every archived file
byte-for-byte against the pushed remote \x60main\x60 commit. The workflow artifact
also contains the latest capture, audited market rows, and archive integrity
and commit-verification reports.

The repository is private. Use this data only for the user's own internal
research and models. Do not publish, export, resell, sublicense, or share the
collected odds corpus with third parties. PropLine's terms prohibit bulk
redistribution. Recheck provider terms if its coverage or plans change.

## Market audit and research limits

The existing market-odds auditor calculates decimal odds, raw implied
probabilities, and no-vig probabilities only for exact two-way Over/Under
pairs at the same quote timestamp, sportsbook, player, game, market, and line.
Incomplete one-sided groups retain raw implied probability but have no no-vig
value.

The market snapshot is collected after the daily model pipeline, but the
evaluator still requires the provider's actual quote timestamp to be no
earlier than the prediction's availability timestamp. Stale quotes are not
made eligible by a later workflow capture. Exact player/game/line matching
and exact event-start matching remain mandatory.

A successful snapshot is not historical odds, closing-line evidence, or proof
of a profitable edge. Closing-line value requires a separately identified
closing observation; it is not inferred from the latest available row.
Positive expected-value rows are research diagnostics only. The collector
does not place bets or generate picks. The default remains \x60NO_BET\x60 until
strict out-of-sample validation and prospective market/closing-line evidence
justify any change.
