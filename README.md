# NHL Betting Research

An auditable research and model-validation platform for NHL markets. The system is designed as a deterministic research and audit tool—not a pick generator.

## Current phase

**Phase 3: baseline model research and chronological validation.** The data foundation and quality gates are in place. The system builds season profiles, last-5/10/20 form, venue and opponent splits, player consistency diagnostics, and historical pregame features built only from strictly earlier game dates. These features are not predictions. No betting recommendations are produced. Market evaluation and parlays remain disabled until broader historical coverage, model calibration, and out-of-sample validation have been demonstrated.

## Non-negotiable safeguards

- Default decision: `NO_BET`.
- Never invent odds, statistics, lineups, injuries, timestamps, or API responses.
- Preserve raw source responses and retrieval timestamps; never overwrite historical snapshots.
- Keep retrieval time separate from event time and market-observation time.
- Reject malformed, duplicate, stale, or incomplete records rather than silently filling them.
- Prevent hindsight leakage: historical decisions may only use information available at decision time.
- Treat unavailable data as unavailable—not as zero.
- Validate individual probabilities before considering parlays.
- Account for dependence between parlay legs; do not assume independence without evidence.
- Keep model versions, configuration, and evaluation results auditable.

## Planned architecture

1. Source collectors with explicit timeouts and provenance.
2. Data validation and freshness checks.
3. Immutable raw snapshots and SQLite metadata.
4. NHL player/team feature engineering.
5. Probability models and market benchmarks.
6. Walk-forward backtesting, calibration, and CLV evaluation.
7. Decision audit: `DATA_SOURCE_FAILURE`, `INSUFFICIENT_DATA`, `NO_BET`, `MODEL_FAILURE`, `PENDING_VALIDATION`, or `QUALIFIED_BET`.
8. Parlay analysis only after individual markets pass validation.

## Repository layout

```
src/nhl_research/   Core Python package
tests/              Automated tests
data/raw/           Local raw snapshots (git-ignored)
data/processed/     Local derived data (git-ignored)
data/database/      Local SQLite database (git-ignored)
.github/workflows/  CI workflows
```

## Setup

Requires Python 3.11 or newer.

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"  # Windows PowerShell
python -m pytest
```

## Automated raw snapshot archive

The scheduled GitHub Actions workflow captures the NHL schedule and scoreboard daily.
After validation, it exports each raw response with its source URL, UTC retrieval
timestamp, content hash, and validation status into `archive/raw/YYYY/MM/DD/`.
Archive files are created exclusively and are never overwritten by the exporter.
The workflow commits new archive files to the `main` branch and also uploads a
90-day SQLite artifact as a convenient secondary copy.

This Git-based archive is durable within the repository, but it is not a substitute
for an independent backup. Monitor repository size and retain a separate backup
before scaling collection volume.

## Data policy

- Do not commit API keys, credentials, sportsbook account data, or private personal information.
- Do not scrape authenticated sportsbook pages or bypass access controls.
- Confirm each data provider's terms and permitted use before integrating it.
- Store source URL, retrieval time (UTC), event identifier, and a content hash with each captured response.
- A current endpoint response is not automatically a valid historical pregame snapshot.
- External data may be delayed, revised, incomplete, or unavailable. Every collector must fail visibly.

## Status

The initial chronological baseline models are experimental research benchmarks only. No predictive model has been validated and no betting edge is claimed. Default status remains `NO_BET`.


## Player performance reports

The manual **Build NHL player performance reports** workflow rebuilds and audits the
player-game CSV before producing descriptive outputs. By default, it includes only
NHL regular-season games (`game_type=2`); preseason, playoffs, and international or
special competitions remain separate. The CLI accepts `--game-type 1`, `2`, or `3`
for a specific competition type, and `--game-type all` for an explicitly mixed report:

- `player_profiles.csv`: season/game-type totals, per-game averages, games with each
  available statistic, and descriptive threshold hit rates.
- `recent_form.csv`: each player's last 5, 10, and 20 games played.
- `venue_splits.csv`: home and away performance summaries.
- `opponent_splits.csv`: player performance against each opponent, inferred only when
  exactly two team abbreviations are present for the game. Rows with fewer than five
  meetings are retained but marked `INSUFFICIENT_SAMPLE`.
- `player_consistency.csv`: long-form last-5/10/20-game diagnostics by player and
  applicable stat, including observed sample count, mean, population standard
  deviation, threshold hit count/rate where a threshold exists, and sample status.
  Minimum stat samples are 4/5, 8/10, and 16/20 respectively; incomplete or smaller
  samples are explicitly flagged.
- `performance_report.json`: run metadata, coverage counts, limitations, and the
  explicit `NO_BET` status.

Threshold checkpoints (goals 1+, points 1+, shots 2+, hits 2+, blocks 1+, goalie
saves 25+) are descriptive reference points only. They are not sportsbook lines,
future probabilities, or betting recommendations. Missing statistics are excluded
from that statistic's denominator rather than treated as zero. Goalie save percentage
is calculated as total saves divided by total shots against.

Recent windows count each player's most recent games played. They are not calendar-day
windows. Population standard deviation is a descriptive variability measure, not a
forecast or probability interval. Sample-status cutoffs are transparent screening
rules, not statistically validated predictive thresholds. These reports describe
observed post-game boxscores and do not establish pregame predictive value. The
current historical sample is limited; model building, betting decisions, and parlays
remain disabled pending broader data and validation.


## Historical pregame feature dataset

The **Build NHL player performance reports** workflow also creates:

- `pregame_features.csv`: one row per played player-game, with lagged overall,
  opponent-specific, and venue-specific rolling features for the last 5, 10, and
  20 prior games. Skater and goalie statistics remain separate.
- `pregame_features_report.json`: feature coverage, configuration, limitations,
  and explicit leakage controls.

Leakage controls are deliberately conservative: features use only games with a
strictly earlier `game_date`, all same-date games are excluded from one another's
history, and history is isolated by player, season, and game type. Current-game
boxscore values are written only as `target_*` labels and are never used as
features. Missing observations remain missing and are excluded from denominators.
Opponent and venue histories include only earlier games against the same opponent
or at the same venue.

This is a historical training/evaluation dataset, not a live pregame feed. Historical
boxscores do not provide historical pregame lineup, injury, odds, or market snapshots.
The feature build does not estimate probabilities or authorize betting; status remains
`NO_BET`.

The workflow also builds an explicit binary outcome-label dataset:

- `prediction_targets.csv`: one row per player-game with separate skater shots-on-goal
  labels (2+, 3+, 4+) and goalie saves labels (25+, 28+, 30+).
- `prediction_targets_report.json`: observed positive/negative/missing counts and
  descriptive prevalence for each threshold.

Labels use inclusive thresholds. Missing target statistics remain blank and are
excluded from denominators; labels for the other position family are blank because
that market is not applicable. These are historical outcomes, not predictions or
future probabilities. Odds, expected value, and closing-line value are not evaluated.
The model-validation phase must use chronological out-of-sample testing and calibration.
Status remains `NO_BET`.

The workflow also fits separate regularized logistic-regression baselines for the six skater/goalie outcome labels. It holds out the latest 20% of unique game dates, keeps all games on a date in the same partition, and compares model Brier score/log loss with a constant training-set prevalence benchmark. The output `baseline_model_report.json` records per-target train/holdout counts and metrics; `baseline_predictions.csv` contains holdout-only probabilities. Models are skipped when configured sample/class minimums are not met. This first single holdout is not repeated walk-forward validation or calibration, and status remains `NO_BET`.

The workflow also runs an independent integrity audit after feature generation:

- `pregame_features_quality.json`: checks complete source-row coverage, duplicate
  player-game keys, target-label equality against the source boxscores, feature
  value finiteness, rolling-window count bounds, summary domains, position-specific
  target separation, missing-value preservation, and the exclusive date cutoff.
- The audit fails the workflow if any integrity check fails. A passed audit is
  not proof of historical pregame availability and is not predictive validation;
  status remains `NO_BET`.

## Repeated walk-forward validation

The **Build NHL player performance reports** workflow also runs expanding-window
walk-forward validation for all six prop labels:

- `walk_forward_predictions.csv`: out-of-fold probabilities for each evaluated
  target and fold. Each prediction is generated by a model trained only on dates
  strictly earlier than that fold's test block.
- `walk_forward_report.json`: fold date ranges, train/test sample and class counts,
  fold-level Brier score and log loss versus that fold's training-prevalence
  benchmark, and pooled out-of-fold metrics.

The default uses the earliest 50% of unique game dates as the initial training
period, then evaluates five consecutive future date blocks. Training expands after
each fold; all games on the same date remain together. A fold is skipped when the
existing minimum row or class-count safeguards are not met. The report exposes
skipped folds and temporal variation rather than hiding them. Pooled out-of-fold
metrics are accompanied by fold-level results and are not a substitute for
probability calibration, market comparison, or genuinely archived pregame data.
The workflow remains `NO_BET`.


## Forward-only probability calibration

The performance workflow now evaluates first-pass Platt calibration using the
walk-forward out-of-fold predictions:

- `calibrated_predictions.csv`: raw and calibrated probabilities for skater
  shots-on-goal targets, with the calibration training-fold history recorded.
  Goalie saves are retained as raw monitoring-only predictions.
- `calibration_report.json`: per-fold raw-versus-calibrated Brier score and
  log loss, a prior out-of-fold prevalence benchmark, reliability bins, and
  expected calibration error.

For each test fold, the calibrator is fitted only on out-of-fold predictions
and outcomes from strictly earlier folds. The first fold is a seed period and
is excluded from calibrated evaluation. Calibration training requires at least
the existing minimum training-row count and minimum examples from each class.
Only the three skater SOG targets are calibrated; goalie-save calibration is
deferred because the current walk-forward results did not consistently beat
the prevalence benchmark.

Calibration is a separate evaluation layer, not a claim of predictive edge.
Reliability statistics are sample-dependent, and no sportsbook odds, closing
line value, expected value, or true historical pregame lineup/injury/market
snapshots are available. The workflow remains `NO_BET`.


## Sportsbook market odds observations

The performance workflow validates the append-only observation ledger at
`data/market/market_odds.csv` and creates:

- `market_odds_audited.csv`: source observations plus decimal odds, raw implied
  probability, and two-way no-vig probabilities when both OVER and UNDER prices
  exist for the same sportsbook, player, event, market line, and timestamp.
- `market_odds_report.json`: row counts, complete/incomplete two-way market
  counts, sportsbook and market coverage, and limitations.

Each observation requires an explicit UTC timestamp, event start time,
sportsbook, event/player identity, market type, half-point line, side, American
odds, source URL, and source record identifier. Observations at or after event
start are rejected. Duplicate market-side observations at the same snapshot
are rejected; historical rows should be appended, not silently overwritten.

The accepted market types are `player_sog` and `player_saves`; sides are
`OVER` and `UNDER`. American odds are converted to decimal odds and raw
implied probability. When both sides are available at the exact same snapshot,
the two implied probabilities are normalized to estimate no-vig probabilities.
One-sided observations retain raw implied probability but do not receive a
no-vig estimate.

The repository starts with an empty CSV ledger. No odds are fabricated, and
the workflow does not scrape authenticated sportsbook pages or bypass access
controls. Only record observations from a source and collection method whose
terms permit it. A current quote is not a historical quote, and the latest
available quote is not automatically the closing line.

This phase currently validates market prices only. It does not yet join live
model probabilities to upcoming events, calculate expected value, or qualify
bets. Those steps require eligible timestamp-aligned model predictions and
market observations. The system remains `NO_BET`.


## Phase 3.4B: timestamp-safe model-versus-market evaluation

The workflow now runs `market_evaluation.py` after auditing sportsbook prices.
It compares prospective skater shots-on-goal probabilities with exact matching
market observations and writes:

- `market_model_comparisons.csv`: model probability for the offered side,
  raw and no-vig market probabilities, probability edge, decimal odds, and
  expected value per one unit staked.
- `market_model_comparison_report.json`: exact-match coverage, timing
  exclusions, unsupported markets/lines, and explicit `NO_BET` status.

Prospective model records belong in `data/market/pregame_model_predictions.csv`.
The required columns are
`prediction_available_at_utc,event_start_utc,model_version,game_id,game_date,player_id,player_name,target_label,model_probability`.
The repository includes an empty header-only template. Do not populate it with
retrospective walk-forward predictions: those records are not proof that a
probability was available before a historical odds observation.

The first supported exact mappings are OVER 1.5 to `sog_2plus`, OVER 2.5 to
`sog_3plus`, and OVER 3.5 to `sog_4plus`. UNDER probabilities are the
complement of the corresponding over probability. Other lines and all goalie
markets are excluded rather than approximated. A prediction is eligible only
when its UTC availability timestamp is no later than the odds observation and
its event-start timestamp matches exactly.

Expected value is calculated as
`model_probability_for_offered_side * decimal_odds - 1`. It is a research
estimate, not a qualified wager. Positive values do not trigger a bet. The
current model pipeline still produces historical validation predictions, not
a live upcoming-game forecast feed, and the market/prediction ledgers begin
empty. Therefore the initial expected result is `NO_ELIGIBLE_COMPARISONS`.
Closing-line value is not calculated because closing observations are not
explicitly identified. Status remains `NO_BET`.


## Phase 3.5A: prospective player-slate intake and audit

The performance workflow now validates the timestamped player-slate intake file
`data/market/pregame_player_slate.csv` and uploads:

- `pregame_player_slate_audited.csv`: accepted player/event observations.
- `pregame_player_slate_report.json`: status counts, confirmed skater candidate
  count, observation coverage, and limitations.

Each row must include UTC observation and event-start timestamps, exact NHL
game/player IDs, game date, team/opponent, position group, participation status,
source URL, and source record ID. Duplicate player/game rows, invalid identities,
unsupported statuses, non-UTC timestamps, and observations at or after event start
are rejected. Supported participation states are `CONFIRMED`, `EXPECTED`,
`QUESTIONABLE`, and `OUT`. Only explicitly `CONFIRMED` skaters are counted as
potential SOG candidates; this is not a projection or a betting signal.

The file begins as an empty header-only template. Do not infer an upcoming lineup
from historical boxscores, and do not label a player confirmed unless the cited
source explicitly supports that status. This phase audits supplied observations;
it does not yet collect lineups, build future-game features, or generate
probabilities. Source reliability and actual model-generation availability still
require separate controls. Status remains `NO_BET`.


## Phase 3.5B: prospective NHL schedule ledger

The daily NHL archive workflow now captures the NHL schedule once, stores the
original response as an immutable raw snapshot with its UTC retrieval timestamp
and content hash, and builds a game-level prospective ledger:

- `data/processed/upcoming_schedule.csv`: one row per scheduled game, including
  observed-at time, event start time, NHL game ID/date, season and game type,
  game/schedule states, home/away team IDs and abbreviations, venue, source URL,
  and source record ID.
- `data/processed/upcoming_schedule_report.json`: row counts, covered game
  dates, event-time range, source provenance, limitations, and `NO_BET` status.

The collector rejects duplicate game IDs, invalid or missing game start times,
invalid game dates, missing team identities, identical home/away teams, and
timestamps without explicit UTC. The CSV and report are uploaded as a workflow
artifact; the original raw API response remains in the permanent snapshot archive.

Each ledger row represents what the NHL schedule endpoint reported at the
recorded observation time. It does not prove that the same schedule was available
at an earlier time, and it does not establish player participation or lineup
status. Later schedule changes must be captured as new timestamped observations;
prior raw snapshots are never overwritten. This phase does not build player
features, generate probabilities, calculate expected value, or qualify bets.
Status remains `NO_BET`.

## Schedule reconciliation timing note

The daily workflow captures a fresh schedule before it processes the player-source
ledger. A human-entered player observation will therefore commonly predate that
workflow's schedule retrieval. Reconciliation treats the later schedule as a
current identity check (game ID, date, event start, and team pairing), not as
evidence that the schedule was available at the earlier player-source timestamp.
Such rows are marked as identity-matched with
`SCHEDULE_IDENTITY_MATCH_SCHEDULE_CAPTURED_AFTER_PLAYER_SOURCE` and counted in
`schedule_captured_after_player_source_rows`. This timing limitation is explicit;
it does not upgrade projected/unverified players to confirmed, and all other
eligibility gates remain in force. Status remains `NO_BET`.

## Phase 3.5C: prospective player-slate/schedule reconciliation

The daily NHL data archive workflow now audits the supplied player-slate ledger
and reconciles every player/game observation against the schedule captured in
the same workflow run. It produces:

- `player_slate_reconciliation.csv`: each accepted player-slate row plus
  schedule observation time, match status, explicit reconciliation reason,
  and a boolean `eligible_sog_candidate` field.
- `player_slate_reconciliation_report.json`: schedule/player row counts,
  matched and excluded counts, reason counts, limitations, and `NO_BET` status.

A match requires exact game ID, game date, event-start timestamp, and the
unordered team/opponent pair to agree with the schedule. The schedule observation
must be no later than the player-source observation. Missing games, identity
mismatches, and invalid observation ordering remain in the output with explicit
exclusion reasons rather than being treated as eligible.

Only an explicitly `CONFIRMED` skater on a matched future game whose schedule
state is `OK` is counted as an eligible SOG candidate. Goalies, uncertain
participation states, and non-future or non-OK schedule states are not SOG
candidates. A schedule match does not independently verify a lineup source or
prove actual participation; a confirmed candidate is not a projection, wager,
or betting signal. No probabilities, expected value, or recommendations are
generated. Status remains `NO_BET`.


## Phase 3.6A: prospective leakage-safe player features

The daily NHL archive workflow now exports the immutable historical player-game
archive and builds a target-free feature row for every schedule-reconciled,
explicitly confirmed skater candidate. The output is uploaded with the
prospective schedule artifact:

- `prospective_player_features.csv`: upcoming player/game identity, source and
  schedule observation timestamps, home/away context, prior-game coverage, and
  rolling overall, opponent-specific, and venue-specific features for the last
  5, 10, and 20 prior games.
- `prospective_player_features_report.json`: row counts, skipped-row reasons,
  feature windows, leakage controls, limitations, and explicit `NO_BET` status.
- `prospective_player_features_quality.json`: an independent audit of candidate
  coverage, duplicate keys, target-column exclusion, date/timestamp cutoffs,
  finite values, rolling-window sample counts, standard deviations, and hit-rate domains.

Feature history is isolated by player, season, and game type. Only historical
games with a `game_date` strictly earlier than the upcoming game's date are
included; all same-date games are excluded. Current/upcoming outcomes and
`target_*` labels are not included. Missing statistics remain missing and
are excluded from feature denominators. Candidates without enough history are
retained with explicit sample counts rather than silently dropped.

Only rows already marked `eligible_sog_candidate=true` by the player-slate /
schedule reconciliation process are processed. That eligibility means the
supplied source marked the skater `CONFIRMED` and the game identity/timing
matched a future NHL schedule record; it does not independently verify the
source or guarantee actual participation.

These features are descriptive model inputs only. They are not probabilities,
expected value, or betting recommendations. The independent audit must pass
for the daily workflow to succeed. The current workflow does not generate
prospective predictions and remains `NO_BET`.


## Phase 3.6B: prospective SOG model-feature compatibility

The daily NHL archive workflow now runs an explicit compatibility audit after
prospective feature generation:

- `prospective_model_compatibility_report.json`: confirms that the prospective
  skater feature columns match the historical SOG model's selected numeric input
  schema, validates populated values as finite numbers, and records the explicit
  count-field alias from `historical_prior_games_available` to
  `prior_games_available`.

Historical and prospective rolling statistics call the same shared
`pregame_features._window_features` implementation, with the same skater
statistics, overall/opponent/venue contexts, and 5/10/20-game windows. The
historical model selects numeric columns from the full combined feature table,
so the prospective SOG input schema also includes goalie-only feature columns;
those columns are deliberately blank for skater rows, matching the historical
training matrix and its median-imputation behavior. Blank values remain blank.
Missing or extra model inputs, reordered model columns, and nonnumeric or
nonfinite populated values fail closed.

This is a schema/calculation compatibility audit only. It does not fit or load
a model, generate probabilities, prove predictive validity, or establish
historical pregame availability of lineup/injury/market information. A separate
production model artifact, training cutoff, and prospective inference process
must be designed and validated before any market comparison. Status remains
`NO_BET`.

## Phase 3.6C: date-scoped prospective SOG model fitting and inference

The daily NHL archive workflow now rebuilds and audits the historical regular-season
pregame feature table and its outcome labels, then runs
`nhl_research.prospective_model` after prospective feature generation and schema
compatibility checks.

This model version is restricted to NHL regular-season game type 2, matching
its historical training and walk-forward validation data. Preseason and playoff
candidates are explicitly skipped rather than scored with a regular-season model.

For each supported upcoming game date and each SOG target (2+, 3+, 4+), the model fitter:

- Uses only labeled skater rows whose historical `game_date` is strictly earlier
  than that upcoming date.
- Requires at least 100 labeled training rows and at least two examples of each
  class; otherwise that target/date is skipped with an explicit reason.
- Uses the same median-imputation, standardization, and L2 logistic-regression
  pipeline used by the historical baseline and walk-forward validation.
- Uses the exact audited 363-column model schema and column order. The prospective
  count-field alias is mapped explicitly before matrix construction.
- Saves each fitted pipeline as a `.joblib` artifact with a manifest containing
  the target, training cutoff, last training date, class counts, feature list,
  scikit-learn version, training-data SHA-256, and model-file SHA-256.
- Generates a prediction only while the candidate event is still in the future,
  with an explicit UTC prediction-availability timestamp and model version.

Outputs include `prospective_model_predictions.csv`,
`prospective_model_report.json`, and
`prospective_models/model_manifest.json` plus the fitted model files. These are
uploaded with the daily workflow artifact and are not committed as raw source data.

If there are no eligible confirmed skater candidates, no model is fitted and no
probabilities are generated. If a target/date lacks sufficient training rows or
class diversity, it is skipped rather than forced through training. The previous
forward-only calibration evaluation did not improve overall proper scoring
metrics, so raw logistic-regression probabilities are retained without a
calibration adjustment.

This phase creates reproducible prospective research forecasts; it does not
establish profitability, positive expected value, closing-line value, or
independence between parlay legs. The market comparison remains a separate
evaluation step, and the system remains `NO_BET`.


## Phase 3.7A: reviewed prospective player-source evidence

The player-slate intake is now an evidence ledger rather than a direct list of
manually asserted participation statuses. Each row records the game/player
identity, source URL and publisher, source class, source claim, source publication
time when available, capture time, and a review state.

Supported source classes are `OFFICIAL_NHL`, `OFFICIAL_TEAM`,
`CREDIBLE_MEDIA`, and `OTHER`. Supported claims distinguish
`CONFIRMED_DRESSED`, `PROJECTED_TO_PLAY`, `QUESTIONABLE`, `OUT`,
`SCRATCHED`, `GOALIE_CONFIRMED_START`, and `GOALIE_EXPECTED_START`.
Claims are translated into the existing player-slate participation states.

A confirmed dressed skater or confirmed starting goalie is passed into the
player-slate audit as `CONFIRMED` only when the row is marked `VERIFIED`,
the source class is official NHL or official team, and the reviewer supplies
a UTC review timestamp. A confirmed claim from a non-official or unreviewed
source is held out of the model pipeline. Projected, questionable, out, and
scratched claims remain non-confirmed states and cannot become SOG candidates.
For each game/player pair, the latest observation supersedes older observations;
same-time conflicts are rejected.

The source evidence workflow checks timestamp ordering, identities, allowed
source/claim values, review-state consistency, and duplicate observations.
The evidence report and source-approved slate are uploaded as workflow artifacts.
The source evidence CSV is a manually maintained input; no lineup scraper or
automatic source authentication is claimed. The source class and publisher are
also user-entered classifications and are not independently authenticated. `VERIFIED` is a human review
attestation that the cited page supports the entered claim, not proof that the
player ultimately participates. NHL.com projected-lineup articles remain
`PROJECTED_TO_PLAY`, not confirmed. The NHL rulebook describes the official
game lineup submission close to face-off, so an earlier projected article
must never be promoted to confirmed status.

This phase strengthens provenance and prevents unverified claims from
triggering prospective inference. It does not generate probabilities or
betting recommendations. Status remains `NO_BET`.

## Phase 3.7B: official publisher domain and team-page validation

Official-source evidence now receives an additional automated URL/publisher
consistency check before it can pass the source evidence gate:

- `OFFICIAL_NHL` must use HTTPS on the NHL.com domain (including its subdomains)
  and the canonical publisher label `NHL.com`.
- `OFFICIAL_TEAM` must use the corresponding official NHL.com club page, and
  both the publisher name and first team-page path segment must match the
  row's team abbreviation.
- Lookalike domains, unrelated NHL.com team pages, and publisher/team mismatches
  are rejected. Non-official source classes remain available for projected,
  questionable, or out observations, but cannot authorize a confirmed claim.
- The team-page mapping is based on the NHL's official member-club directory:
  https://www.nhl.com/info/nhl-affiliates-member-clubs

This validates the source URL's official NHL.com host and team-page identity;
it does not automatically fetch the page, verify its contents, or authenticate
the human reviewer. `VERIFIED` remains a human attestation that the cited page
explicitly supports the claim. Projected lineup material remains `EXPECTED`,
never `CONFIRMED`. The system remains `NO_BET`.

## Phase 3.7C: auditable source excerpts for confirmed player claims

The manually maintained source evidence ledger now records two additional fields:
`source_evidence_excerpt` and `source_evidence_locator`. Every `VERIFIED`
observation must include a short excerpt (maximum 500 characters) and a page
locator (maximum 160 characters), such as a lineup heading or section name.
Both fields are retained in the source-approved artifact for later review.

For a verified `CONFIRMED_DRESSED` or `GOALIE_CONFIRMED_START` claim, the
excerpt must also contain the exact entered player name. This is an identity
consistency check only; it does not determine whether the words actually prove
the player is dressed or starting. The human reviewer remains responsible for
reading the cited official source and selecting the correct claim. Projected
articles remain `PROJECTED_TO_PLAY` and cannot be upgraded by this check.

The current unverified McDavid projection remains valid with blank excerpt and
locator fields because it is not a verified confirmation. No model or betting
status changes: the default remains `NO_BET`.


## Phase 3.7D: explicit reviewer confirmation checklist

The player-source evidence ledger now requires three separate reviewer attestations
for every `VERIFIED` observation:

- `review_player_identity=YES`: the reviewer checked that the source refers to
  the exact player represented by the entered NHL player ID and name.
- `review_team_identity=YES`: the reviewer checked that the source refers to
  the player's entered team for the exact game.
- `review_claim_support=YES`: the reviewer checked that the cited source
  explicitly supports the selected participation claim (for example,
  confirmed dressed versus merely projected).

All three must be exactly `YES` before a verified observation can pass. A
`NO`, blank, or other value fails the audit. Unverified observations must leave
all three checklist fields blank. The three attestations are preserved in the
source-approved artifact for later review.

These are explicit human review checkpoints, not automated proof. The program
does not authenticate the reviewer, fetch or interpret the cited page, verify
the player ID against a live roster, or establish actual participation. The
official-source, timestamp, excerpt, locator, and confirmed-claim controls
continue to apply. Projected observations remain non-confirmed, and the system
remains `NO_BET`.


## Phase 3.8A: game-day lineup and starting-goalie evidence types

The source evidence ledger now records a controlled `source_evidence_type`
alongside each claim. Supported types distinguish official game rosters,
official lineup announcements, official starting-goalie announcements,
official game previews, projected lineups, injury reports, and other sources.

Confirmation is claim-specific:

- `CONFIRMED_DRESSED` is accepted only with
  `OFFICIAL_GAME_ROSTER` or `OFFICIAL_LINEUP_ANNOUNCEMENT`.
- `GOALIE_CONFIRMED_START` is accepted only with
  `OFFICIAL_STARTING_GOALIE_ANNOUNCEMENT`.
- A goalie expected to start remains `EXPECTED`; a projected lineup or game
  preview cannot satisfy either confirmed claim's evidence-type requirement.
- Confirmed goalies remain in the goalie position group and are counted
  separately. They are not SOG candidates.

The audit reports approved confirmed skaters and confirmed starting goalies
separately, plus counts by evidence type. The source evidence type is a
human-entered classification: the program still does not fetch or interpret
the cited page, authenticate the reviewer, or establish actual participation.
Official-domain, timestamp, excerpt, locator, and reviewer-checklist gates
continue to apply. Historical model inputs and model-fitting rules are
unchanged. The system remains `NO_BET`.


## Phase 3.8B: game-day lineup coverage audit

The daily workflow now audits approved player evidence against every game in
the captured schedule and emits one row per scheduled team/game. It counts
confirmed, expected, questionable, and out skater observations separately
from goalie-start observations.

Skater coverage statuses include `CONFIRMED_PARTIAL`, `PROJECTED_ONLY`,
`QUESTIONABLE_ONLY`, `STATUS_ONLY`, and `NO_PLAYER_EVIDENCE`. Goalie
coverage separately distinguishes `CONFIRMED_START`, `EXPECTED_START`,
`QUESTIONABLE`, `STATUS_ONLY`, and `NO_GOALIE_EVIDENCE`.

This is an evidence-coverage audit, not a claim that a lineup is complete.
One confirmed skater means partial confirmation only; no evidence means
unknown, not out. Confirmed goalies never count as skaters. Game/date/team
identity and duplicate player-game keys are checked. No predictions or
betting recommendations are generated; the system remains `NO_BET`.


## Phase 3.8C: timestamped NHL gamecenter lineup-source capture

The daily archive workflow now captures the NHL gamecenter boxscore endpoint for
scheduled games in the next 36 hours (maximum 20 games per run). Each accepted
response is identity-checked against the schedule and appended to SQLite with its
retrieval timestamp, source URL, event ID, and content hash. The existing immutable
archive step then exports these raw observations alongside schedule and scoreboard
snapshots.

The capture report and team-level CSV record the number of forwards, defensemen,
and goalies listed by the source. These are **source-listed player counts only**:
this collector does not infer who dressed, who is scratched, or which goalie starts.
It does not create approved player-source evidence, change participation status, or
create model candidates. Any confirmed lineup or starter claim must still pass the
human-reviewed evidence gate with an appropriate official source, excerpt, locator,
and reviewer checklist. Failed captures and identity mismatches are reported rather
than silently treated as empty rosters. Status remains `NO_BET`.


## Phase 3.8C follow-up: pregame gamecenter response handling

The prospective gamecenter collector now accepts a valid game identity response
even when the NHL API has not yet published `playerByGameStats`. Such responses
are archived as timestamped observations with status
`BOXSCORE_CAPTURED_NO_PLAYER_STATS`; player counts remain blank rather than
being represented as zero. If player statistics are present, their structure
and player IDs are validated strictly. The historical completed-game boxscore
validator remains unchanged and strict.

Actual fetch and validation failures now include a bounded error message in the
capture CSV, in addition to the exception class, to make subsequent failures
diagnosable. This collector still does not confirm dressed players or starting
goalies. Betting status remains `NO_BET`.


## Phase 3.8D: repeated game-day lineup monitoring

A separate GitHub Actions workflow, `.github/workflows/lineup-monitor.yml`, now
checks the NHL schedule and captures gamecenter boxscore observations every
30 minutes. It is also available for manual dispatch. Each run checks games
scheduled to start within the next 12 hours (maximum 20 games), captures a
fresh timestamped response, and appends the raw payload to the immutable
`archive/raw` history.

The monitor analyzes gamecenter snapshots from the latest three days for games
still marked future on the latest schedule. The bounded scan avoids repeatedly
parsing the entire multi-season raw archive. It produces:

- `lineup_monitoring_history.csv`: one row per game/team/snapshot, with capture
  time, source-listed forward/defense/goalie IDs and counts, and added/removed
  player IDs relative to the previous snapshot where player statistics were
  available.
- `lineup_monitoring_summary.csv`: one row per upcoming game, including the
  number of archived observations, first observed player-statistics availability,
  latest availability state, and count of team player-list changes.
- `lineup_monitoring_report.json`: coverage totals, history counts, limitations,
  and explicit `NO_BET` status.

The reported first availability timestamp is only the first time this collector
observed player statistics; the NHL may have published them earlier between
checks. Added/removed IDs describe changes in the API response only. They do
not establish scratches, dressing status, or a starting goalie. A listed goalie
is not automatically a confirmed starter. Any confirmed player or goalie claim
must still pass the existing human-reviewed official-source evidence gate.

The daily archive workflow and recurring monitor share a single GitHub Actions
concurrency group so their immutable raw archive commits are serialized. Both
workflows retain timestamped raw snapshots; monitoring artifacts are retained
for 90 days. This phase creates a repeat-observation history only: no player
probabilities or betting recommendations are generated, and status remains
`NO_BET`.


## Phase 3.8E: gamecenter play-by-play roster-spot reconnaissance

The recurring lineup monitor now captures the NHL gamecenter play-by-play
endpoint for the same upcoming-game window as the boxscore collector. The
collector preserves each raw response with its retrieval timestamp and hash,
and separately reports whether the optional `rosterSpots` field is present.

Outputs include `roster_spot_capture.csv` and
`roster_spot_capture_report.json`. When the field is present, player IDs are
validated and retained as a game-level list. The collector does not infer team
assignment from the list, and does not classify any player as dressed, confirmed,
scratched, or a starting goalie. An absent field is reported as
`NOT_YET_AVAILABLE`; an empty array, if explicitly returned, is recorded as
available with zero entries. Capture failures remain distinct from missing data.

These observations are exploratory source evidence only. The first observed
availability timestamp is not necessarily the NHL publication timestamp, and
a player ID in `rosterSpots` is not proof of participation. Any confirmed
claim must still pass the existing official-source and human-review evidence
gate. The system remains `NO_BET`.


## Phase 3.8F: normalized roster-spot team and position audit

The play-by-play collector now uses the observed `rosterSpots` object fields:
player ID, team ID, position code, displayed name, and sweater number. It
validates that each roster spot's team ID is one of the scheduled game's home
or away team IDs, and that the play-by-play home/away identity agrees with the
schedule when those fields are present.

In addition to the game-level `roster_spot_capture.csv`, it writes
`roster_spot_players.csv` with one timestamped row per source-listed player.
The report includes home/away source-list counts and goalie-position counts.
These counts describe the API's roster list only: a `G` position code is not
a confirmed starter, and a listed skater is not confirmed dressed. The raw
source response remains archived unchanged. Empty arrays remain distinct from
missing fields, and invalid team IDs fail that game's normalized capture.
The system remains `NO_BET`.


## Phase 3.8G: repeated play-by-play roster-spot history

The scheduled lineup monitor now audits timestamped play-by-play snapshots
across its three-day raw archive lookback. It distinguishes a missing
`rosterSpots` field from an explicitly empty array and from a populated
source list. For each scheduled team/game it records source-listed player and
goalie-position counts, first observed field availability, first observed
nonempty list, and player-ID additions/removals between snapshots.

Outputs:
- `roster_spot_history.csv`
- `roster_spot_history_summary.csv`
- `roster_spot_history_report.json`

Every row remains `NOT_ESTABLISHED` for participation. A player appearing
or disappearing from this API list is not classified as dressed, scratched,
or starting. Goalie position is not a starter announcement. The first
observation timestamp is bounded by the monitor cadence, not exact NHL
publication time. The system remains `NO_BET`.


## Phase 3.8H: roster/evidence identity reconciliation

The scheduled lineup monitor now validates the human-reviewed player evidence
ledger and compares its latest upcoming-game player IDs with the latest
team-specific `rosterSpots` observations. It writes:

- `pregame_player_slate_source_approved.csv` and
  `player_source_evidence_report.json`: current evidence-gate output.
- `roster_evidence_reconciliation.csv`: one row per evidence ID and
  source-listed roster-only ID.
- `roster_evidence_reconciliation_report.json`: match, timing, team-conflict,
  missing-field, empty-list, and roster-only counts.

The reconciliation validates exact game/date/event/team identity. It distinguishes
a matching roster observation captured before the evidence observation from one
captured after it; later observations are never backdated. It also distinguishes
a missing `rosterSpots` field from an explicit empty array. Player IDs listed
for the opposing team are flagged as team conflicts. Roster-only IDs remain
unclassified by participation status.

A matching ID/game/team is identity consistency only. The roster history does
not establish player position or prove that a player dressed; goalie IDs do not
establish starting-goalie status. No automated status upgrade occurs, and the
workflow remains `NO_BET`.


## Phase 3.8I: richer roster identity auditing

Repeated roster history now preserves per-player NHL source details alongside each
team observation: player ID, displayed name, team ID, position code, and sweater
number when available. The cross-source reconciliation compares reviewed evidence
with those fields and reports player-name and position-family consistency flags.

These are diagnostics, not participation evidence. Name formatting differences can
produce a mismatch flag and require human review. A position-family match does not
prove that a player dressed, and a goalie position code does not identify the starter.
No roster-only player is promoted into the reviewed evidence ledger. The pipeline
continues to preserve the supplied participation status and remains `NO_BET`.


## Phase 3.8J: normalized player-level roster observations

The lineup monitor now exports `roster_player_observations.csv`, with one row
per player per captured team/game roster observation. Each row preserves the
capture timestamp, game/team identity, player ID and displayed name, team ID,
position code and position family, sweater number when available, snapshot ID,
payload SHA-256, and source URL.

Repeated captures intentionally remain separate observations. Missing
`rosterSpots` fields and explicit empty arrays are reported separately and
produce no player rows. The independent normalization audit requires the
per-player detail IDs to exactly match the source-listed IDs and keeps
`participation_confirmation=NOT_ESTABLISHED`. A roster listing is not proof
that a player dressed or started in goal. The output is research data only;
`NO_BET` remains in force.


## Phase 3.8K: independent normalized roster-player quality audit

The recurring lineup monitor now independently audits
`roster_player_observations.csv` against the timestamped team-level roster
history that produced it. The audit checks the exact output schema (including
header-only exports), UTC timestamp formatting, game/team identity, HTTPS
source provenance, SHA-256 formatting, unique snapshot/team/player keys,
source-list and player-detail ID agreement, position-family mapping, and
one-to-one source-to-output reconciliation.

The audit rejects any output row that changes the source participation marker
from `NOT_ESTABLISHED`. Missing roster fields and explicit empty arrays remain
separate source-observation counts and must not generate player rows. A
successful audit establishes internal consistency with the captured history;
it does not authenticate the NHL endpoint or prove dressing, participation,
or starting-goalie status. The system remains `NO_BET`.


## Phase 3.8L: roster-source coverage and freshness monitoring

The recurring lineup monitor now emits `roster_source_coverage.csv` and
`roster_source_coverage_report.json`. Coverage is reported separately for
each scheduled game/team and distinguishes:

- `POPULATED`: at least one captured rosterSpots array contained player rows.
- `EMPTY_ONLY`: rosterSpots was available, but all captured arrays for that
  team were explicitly empty.
- `FIELD_NOT_AVAILABLE`: captures exist, but the rosterSpots field was never
  present.
- `NO_CAPTURE`: no matching play-by-play capture exists for a game within the monitor's 12-hour selection window.
- `OUTSIDE_MONITOR_WINDOW`: the game is beyond the 12-hour selection window and has not yet been selected for capture.

The report also records first observed availability and first populated-list
times, latest source status, capture age, minutes until scheduled start, and
source-list changes. Freshness is `FRESH` at or below the configured 60-minute
threshold, `STALE` above it, `NO_CAPTURE` when a game in-window has no
observation, or `NOT_IN_WINDOW` when the game has not entered the 12-hour
capture window.
The threshold is a monitoring convention, not an NHL service-level guarantee.

Coverage counts describe only the observations captured by this monitor.
They do not establish exact NHL publication times, player participation,
scratch status, or starting-goalie status. Empty and missing source data remain
distinct, and the system remains `NO_BET`.


## Phase 3.8M: reviewed player-evidence freshness and review queue

The recurring lineup monitor now audits the age of each latest approved player
source observation and writes `player_evidence_freshness.csv` and
`player_evidence_freshness_report.json`. The default review threshold is
60 minutes, with a six-hour priority window before scheduled event start.

Rows are classified as:
- `FRESH`: source observation is no older than the configured threshold.
- `STALE`: source observation is older than the threshold and is queued for
  human review before game time.
- `EVENT_STARTED`: scheduled event start has passed; the row is closed for
  pregame review.

Review priorities distinguish `CURRENT`, `REVIEW_BEFORE_GAME`,
`REVIEW_NOW`, and `CLOSED`. The output preserves the original participation
status and source/reviewer timestamps. A stale confirmation is not automatically
downgraded, and this audit does not infer scratches, dressing status, or a
starting goalie. Age is measured from observation time, not source publication
time; thresholds are review conventions, not proof that evidence is true or
false. No probabilities or betting recommendations are generated, and
`NO_BET` remains active.


## Phase 3.8N: prioritized game-day human review queue

The recurring lineup monitor now combines the approved-player evidence freshness
audit with per-team roster-source coverage and writes:

- `game_day_review_queue.csv`: ranked team/game review items plus individual
  player-evidence review items.
- `game_day_review_queue_report.json`: queue totals, priority counts, missing
  evidence counts, stale-evidence counts, limitations, and `NO_BET` status.

Team-level items are included for every future scheduled team/game, even when
there are no approved player observations. Missing evidence is explicitly
unknown coverage, never an `OUT` or scratched designation. Team rows prioritize
manual official-source checks when a game is approaching and no approved
evidence exists. Roster source statuses such as empty, unavailable, or no
capture are surfaced as review context, not interpreted as lineup status.

Player-level items preserve each audited participation status and freshness
classification. Stale player observations are prioritized for human re-check;
fresh observations remain monitoring items. Completed or already-started games
are excluded from the pregame queue while remaining visible in the separate
evidence-freshness audit.

The queue is an operational checklist, not a prediction or betting signal.
A populated NHL `rosterSpots` list does not prove dressing or starting-goalie
status; an explicitly empty list does not mean the lineup is empty. No
participation status is automatically promoted or downgraded, and the system
remains `NO_BET`.


## Phase 3.8O: append-only human-reviewed player evidence updates

The lineup monitor now checks the manually maintained
`data/market/pregame_player_slate.csv` against the immediately preceding Git
version before running the normal source-evidence audit.

The guard requires:
- Every prior observation row to remain unchanged and present.
- The ledger schema and column order to remain stable.
- Each new observation to have a unique, nonblank `source_record_id`.
- A new observation for an existing game/player to have a strictly later
  `observed_at_utc` timestamp.
- New observation timestamps to be explicitly UTC.

A correction or changed lineup report must be entered as a new row, not by
editing the old row. The existing evidence gate then validates source type,
claim/evidence compatibility, source excerpt and locator, reviewer checklist,
and timestamps. Its latest-observation logic determines the current status
without deleting the earlier record.

The workflow captures the prior committed ledger version and publishes
`player_evidence_ledger_report.json` with the audit results. This guard
establishes append-only record integrity, not source authenticity or truth.
Human review remains required, participation is not inferred from roster
listings, and `NO_BET` remains active.


## Phase 3.8P: controlled game-day player evidence update worksheet

The lineup monitor now builds
`game_day_evidence_update_worksheet.csv` and its JSON report from the
current future-game review queue. The worksheet includes only actionable
team/game review rows (`REVIEW_NOW`, `REVIEW_BEFORE_GAME`, and
`CHECK_SOURCE_COVERAGE`).

The worksheet pre-fills only game ID, game date, event start, team, and
opponent from the captured schedule. Player identity, position, source
publication time, source type, claim, evidence type, publisher, reviewer
attestations, excerpt, locator, URL, and record ID are left blank. It never
copies IDs or names from `rosterSpots` and never creates a participation
claim.

**Manual update procedure:**
1. Open the latest `nhl-lineup-monitoring` workflow artifact and inspect
   `game_day_evidence_update_worksheet.csv` for the team/game needing review.
2. Independently open an appropriate official NHL or official team source.
   Confirm the exact player identity, team, game, and what the source actually
   says. A projected lineup or preview is not proof that a skater dressed.
3. If the source supports a new observation, complete a new row using the
   worksheet's prefilled game identity. Use a fresh UTC `observed_at_utc`,
   the source publication time when available, the supported source claim and
   evidence type, source URL, a short exact excerpt, locator, and unique
   `source_record_id`.
4. For a confirmed skater, use `CONFIRMED_DRESSED` only when the official
   game roster or official lineup announcement actually supports it. For a
   confirmed goalie starter, use `GOALIE_CONFIRMED_START` only with an
   official starting-goalie announcement. Otherwise retain an appropriate
   non-confirmed claim such as `PROJECTED_TO_PLAY`, `QUESTIONABLE`, or
   `GOALIE_EXPECTED_START`.
5. For `VERIFIED` rows, enter the source publication timestamp, review
   timestamp, all three reviewer checklist values as `YES`, excerpt and
   locator. Review must occur after observation and before event start.
6. Add the completed observation as a **new row** to
   `data/market/pregame_player_slate.csv` in GitHub's web editor. Do not
   change or delete existing rows. Commit the change, then run the lineup
   monitor.

The append-only ledger audit and source-evidence audit will reject modified
history, duplicate record IDs/timestamps, invalid source classifications,
unsupported confirmation claims, missing review attestations, and
post-start observations. The worksheet itself is an artifact-only aid and
is never read as evidence by the pipeline. It does not authenticate source
content or prove participation. The system remains `NO_BET`.


## Phase 3.8Q: pre-submission player evidence validation

A separate, header-only input file,
`data/market/player_evidence_submission.csv`, is available for proposed
new evidence rows. The lineup monitor validates this file against the latest
captured schedule and the current append-only evidence ledger before the normal
source-evidence audit.

The validator checks exact game/date/event/team identity, future-event state,
UTC observation timing before puck drop, later observations for an existing
game/player, unique record IDs, complete rows, and the production source-evidence
rules for official domains, claim/evidence compatibility, excerpts, locators,
and reviewer attestations. Completely blank template rows are ignored; partial
rows fail closed.

Validated rows are written only to
`player_evidence_submission_validated.csv` as a staging artifact. The validator
never modifies or appends to `pregame_player_slate.csv`. A human must inspect
the staging output, then deliberately copy approved new rows into the permanent
ledger as new rows. The append-only ledger audit and regular source-evidence
audit still run afterward. A passing validator does not authenticate the source
or prove participation. No predictions or recommendations are created;
`NO_BET` remains active.


## Phase 3.8R: publish pre-submission validation artifacts

The recurring lineup monitor artifact now includes both outputs from the
Phase 3.8Q pre-submission validator:

- `player_evidence_submission_validated.csv`: the staging rows that passed
  structural, schedule, timestamp, uniqueness, and source-evidence checks.
- `player_evidence_submission_validation_report.json`: row counts, validation
  status, source-gate status, and the explicit `ledger_modified: false` marker.

These outputs were already generated by the workflow, but were not included in
the uploaded artifact file list. This phase corrects that visibility gap so a
human reviewer can inspect the exact staging result without needing to extract
it from workflow logs. The validated CSV remains staging-only; it is not
automatically promoted, merged, or appended to the permanent ledger.

The normal append-only ledger audit and source-evidence audit remain separate
required gates. A successful validation is not proof of participation or
source authenticity, and `NO_BET` remains active.


## Phase 3.8S — human-review-only evidence promotion shortlist

The lineup monitor validates proposed evidence submissions in staging, applies
the production source-evidence gate to those staged rows, and builds a separate
promotion-review shortlist. Only rows that are VERIFIED, use an official NHL/team
source, and appear in the source-gate-approved latest-observation output are
included in `player_evidence_promotion_review.csv`. Held rows are counted by
reason in `player_evidence_promotion_review_report.json`.

The shortlist uses the exact permanent-ledger schema for easier human inspection,
but it is not an automatic promotion. The workflow never appends, edits, or
replaces `pregame_player_slate.csv`. The append-only audit and production
source-evidence audit remain mandatory after any deliberate human-approved
ledger update. A VERIFIED projected/expected claim is not proof of participation
or a confirmed starting goalie. Status remains `NO_BET`.


## Phase 3.8T — independent evidence-to-SOG eligibility gate

The recurring lineup monitor now independently audits the transition from the
latest source-approved player evidence to a prospective skater SOG candidate.
It writes `player_slate_eligibility.csv` and
`player_slate_eligibility_report.json`.

A row passes only when the latest upstream-approved evidence is explicitly
`CONFIRMED`, identifies a skater, cites an official game roster or official
lineup announcement, is still `FRESH` and `CURRENT`, and matches a future,
`FUT`/`OK` schedule row with exact game/date/event/team identity. Both
source and schedule observations must precede puck drop. Every excluded row
is retained with a specific `eligibility_reason`; missing evidence is not
interpreted as an injury or scratch.

This is a second, independent handoff audit, not automatic evidence promotion.
The upstream source gate continues to ensure that later unverified observations
supersede earlier ones. The permanent ledger is never modified by this phase.
The audit creates no probabilities or bets, and `NO_BET` remains active.


## Phase 3.8U — independent downstream SOG eligibility audit

The daily archive workflow now rebuilds reviewed-evidence freshness from the same run's source-approved evidence and captured schedule, then produces the independent player_slate_eligibility.csv gate before prospective features and model inference are evaluated. After inference, a separate audit checks that every feature row maps to an ELIGIBLE game/player record and preserves exact game/date/event/player/team identity, confirmed-skater status, and pre-event source/feature timestamps. Every prediction must map to both an eligible evidence row and a feature row, use one of the supported SOG targets, contain a valid probability, and have been made before event start.

The audit writes prospective_prediction_eligibility_report.json and fails the workflow on an ineligible or unmatched downstream row, duplicate key, identity/timing mismatch, unsupported target, or invalid probability. Empty eligibility/features/prediction inputs are valid and remain NO_BET. Eligibility and audit outputs are included in the daily artifact for inspection.

This is an independent integrity check of the current workflow run; it does not authenticate source truth, promote evidence, modify the append-only ledger, prove profitability, or authorize a wager. The system remains NO_BET.

## Phase 3.8V — adversarial downstream eligibility-lineage checks

The independent prospective feature/prediction eligibility audit now verifies
that eligibility rows have internally consistent confirmed-skater gate fields.
For each feature row, it checks exact player/game identity and team/opponent
identity, validates the game date and UTC timestamps, requires player and
schedule observations to precede feature generation, and requires all of those
timestamps to precede event start.

For each prediction, the audit requires a matching feature and eligible
evidence row, exact event and player identity, a supported SOG target, a valid
probability, and a prediction timestamp that is both before event start and
not earlier than the matched feature generation. Duplicate feature and
prediction keys fail closed. Non-UTC timestamps, inconsistent eligibility
fields, and identity/timing mismatches are rejected.

Adversarial tests cover team mismatch, duplicate features, duplicate
predictions, source observations after feature generation, predictions before
feature generation, inconsistent eligibility fields, and non-UTC timestamps.
These checks improve internal pipeline integrity only; they do not authenticate
source truth, establish betting value, or authorize a wager. `NO_BET` remains
active.


## Phase 3.8W — fail-closed workflow enforcement tests

The downstream eligibility audit now has a CLI-level failure-path test using
isolated temporary CSV files. The test deliberately supplies a feature row for
an excluded player and verifies that the real command exits nonzero while
writing a diagnostic report with `status=FAILED`, explicit errors,
`betting_status=NO_BET`, and `permanent_ledger_modified=false`. No production
ledger, archive, or workflow data is touched by this test.

The daily workflow makes the permanent raw snapshot archive commit explicitly
conditional on `success()`. Because the independent eligibility audit runs
before that commit, an audit failure prevents the archive-commit step from
running. The prospective artifact upload remains `always()` so failed-run
diagnostics, including the eligibility report when generated, remain available
for inspection.

A workflow-structure regression test verifies the audit/commit/upload ordering,
the success-only archive condition, and failure-diagnostic artifact retention.
These tests verify the designed failure path and workflow ordering; they do not
claim that the NHL evidence is authentic or that any wager is justified.
`NO_BET` remains active.


## Phase 3.8X — isolated fail-closed archive integration test

A separately dispatchable GitHub Actions workflow,
`.github/workflows/fail-closed-integration-test.yml`, injects a deliberately
invalid eligibility handoff using temporary synthetic CSV files. The test
invokes the real prospective feature/prediction eligibility CLI and expects
it to fail and write a diagnostic report.

The simulated archive-commit step uses the same `if: success()` gate as the
production archive commit. It must be skipped after the injected audit failure.
The workflow uploads the failure report and an archive-commit sentinel with
`if: always()`; a separate verification job checks that the report says
`FAILED`, retains errors, remains `NO_BET`, marks the permanent ledger
unmodified, and that the sentinel remains `NOT_RUN`.

This test uses only synthetic files and read-only repository permissions. It
does not write to `archive/raw`, push commits, access or alter the permanent
player evidence ledger, or generate betting recommendations. The injected
audit job is expected to show a failure because the test deliberately triggers
the fail-closed condition; the verification job must pass for the integration
test to be considered successful. The production daily archive workflow is
not modified by this test phase.


## Phase 3.8Y — independent immutable raw-archive integrity audit

The daily archive workflow now runs a separate read-only audit immediately
after exporting SQLite snapshots and before the permanent archive commit.
The audit recursively checks every JSON snapshot for required metadata,
valid VALID status, HTTPS source provenance, timezone-aware retrieval time,
matching year/month/day directory, duplicate capture identities (source, database-local snapshot ID, and retrieval timestamp), and a SHA-256 digest
that matches a deterministic serialization of the stored payload.

The audit writes raw_archive_integrity_report.json, which is included in
the daily diagnostic artifact. Any malformed file, missing archive, duplicate
snapshot ID, directory/date mismatch, invalid metadata, or payload-hash
mismatch fails the workflow. Because the archive commit remains gated by
if: success(), an integrity failure prevents new archive files from being
committed. The audit never edits, repairs, deletes, or rewrites archive files.

Automated tests cover valid snapshots, payload tampering, duplicate IDs,
date-directory mismatch, empty archives, and malformed JSON. This verifies
internal file integrity against the recorded payload hash; it does not prove
the source response was authentic or provide an independent off-repository
backup. No model or betting decision is authorized; NO_BET remains active.


## Phase 3.8Z — isolated raw-archive recovery and replay test

After the independent raw-archive integrity audit, the daily workflow now replays
every archived JSON snapshot into a disposable SQLite database created inside a
temporary directory. Each archived payload is decoded and hash-checked, restored
through the same validated snapshot-storage interface used by collection, and
compared field-for-field with the resulting SQLite record (source, URL, retrieval
timestamp, event ID, payload hash, canonical payload JSON, and validation status).

The recovery database is temporary and is deleted when the test finishes. The
workflow never points replay at the production capture database, and the test
does not modify archive files or the permanent player evidence ledger. The
raw_archive_replay_report.json diagnostic records files found, snapshots
restored and verified, errors, and explicit no-mutation flags. Any replay or
comparison failure blocks the permanent archive commit. Automated tests cover
successful recovery, payload tampering, timezone-naive timestamps, empty
archives, and malformed JSON. This verifies recoverability of the archived
records, not NHL source authenticity, off-repository backup availability, model
quality, or betting value. NO_BET remains active.


## Phase 3.8AA — current capture-to-archive completeness reconciliation

The daily archive workflow now performs a separate source-to-archive reconciliation
after the integrity and isolated replay audits and before the permanent archive
commit. It reads the current run's SQLite capture database and every JSON record
in the cumulative archive. Each current database snapshot must have an exact
archive match on source, source URL, retrieval timestamp, event ID, payload hash,
canonical payload, and validation status. Database payload hashes are recomputed
independently. Missing matches, malformed archive records, or database read errors
fail the workflow and block the archive commit.

Important scope distinction: the workflow initializes a fresh SQLite capture
database on each run, while archive/raw accumulates records across runs. Therefore
older archive records are expected not to appear in the current-run database;
they are counted as historical archive-only records and are not mislabeled as
orphans. The preceding isolated replay phase verifies that archived records can
be restored into a temporary SQLite database. This reconciliation does not modify
the database or archive, and it does not establish off-repository backup coverage,
source authenticity, model quality, or betting value. NO_BET remains active.


## Phase 3.8AB — independent verification of the committed raw archive

After the daily workflow commits and pushes the raw archive, a separate read-only
step fetches the current remote `main` ref and verifies the commit-to-remote
handoff. It compares the complete set of working-tree archive JSON paths with
the paths present in the commit tree, checks each archive file byte-for-byte
against the committed blob, and requires the archive commit to be an ancestor
of the fetched remote `origin/main` ref.

The verification report records the commit SHA, remote reachability, file
counts, byte-for-byte comparisons, missing/uncommitted paths, errors, and
explicit no-mutation flags. The report is uploaded with the daily diagnostic
artifacts. If the push did not preserve the commit on remote main, an archive
file is uncommitted, a committed file is absent from the working tree, or any
committed blob differs from the archive file, the workflow fails closed.

Automated tests use isolated temporary Git repositories to cover a valid
commit, working-tree tampering, uncommitted files, missing working-tree files,
a reachable remote ref, and an unrelated remote history. This verifies
repository commit/remote preservation and file-byte consistency; it does not
prove off-site backup independence, NHL source authenticity, or betting value.
The verifier is read-only and `NO_BET` remains active.


## Phase 3.8AC — recovery directly from the committed remote archive

After the archive commit has been pushed and independently verified on remote
`main`, the daily workflow now extracts `archive/raw` directly from the
fetched `origin/main` Git commit into a disposable temporary directory. It
then replays every extracted JSON snapshot into a second temporary SQLite
database and verifies each restored record through the existing validated
snapshot-storage interface.

This recovery test deliberately reads the committed Git tree, not the runner's
working-tree archive files. It therefore tests the actual remote committed copy
as the recovery source. The report records the remote ref and commit SHA, number
of committed files extracted, snapshots restored and verified, errors, and
explicit no-mutation flags. A missing remote ref, empty committed archive,
malformed snapshot, extraction issue, or replay mismatch fails the workflow.

The temporary extraction and recovery database are removed automatically.
The test does not modify the repository, production database, permanent archive,
or player evidence ledger. It verifies recoverability from the Git-hosted
committed archive, not an independent off-provider backup, NHL source
authenticity, model quality, or betting value. `NO_BET` remains active.


## Phase 3.9A — timestamped sportsbook market intake and evaluation

The tracked `data/market/market_odds.csv` is the controlled manual market-observation
ledger. It is intentionally header-only until genuine observations are captured.
The daily workflow audits this ledger and then compares supported SOG prices with
prospective predictions that were timestamped no later than the market observation.
The resulting audited odds, market comparison CSV, and reports are uploaded as
workflow artifacts. The workflow never invents or fills market prices.

For each visible price observation, record one row for each side (OVER and UNDER
when both are available), using the exact player/game identity from the NHL
schedule and approved player evidence. Record the UTC time the price was actually
seen, the exact event start, sportsbook name (for example, Bet365), exact line,
American odds, HTTPS source page, and a unique source record ID. Do not copy a
price from a later time and label it as historical. One-sided markets are retained
but do not receive a no-vig probability. Two-way prices are paired only when
observation time, event time, sportsbook, game, player, market, and line all match.

The validator rejects missing or duplicate source record IDs, non-HTTPS source
URLs, non-UTC timestamps, odds observed at/after event start, invalid odds/lines,
and duplicate market-side snapshots. This is a manual capture process until an
authorized, terms-compliant odds data provider is selected. Do not scrape
authenticated sportsbook pages, bypass access controls, or use an undocumented
Bet365 endpoint. The repository does not currently have an authorized Bet365
feed/API integration.

Market comparisons are diagnostics, not betting picks. A prediction must match
the exact player/game/SOG threshold and be available before the odds observation.
Unsupported lines are not approximated. The report keeps `NO_BET` regardless of
positive model-edge or expected-value diagnostics; no parlay is generated and no
market observation is automatically promoted or rewritten.

## Private ticket outcome analytics

The local-only ticket ledger can summarize settled leg outcomes by market and side.
Run:

```powershell
$env:PYTHONPATH = "$PWD\\src"
python -m nhl_research.ticket_tracking --database data/private/ticket_tracking.sqlite3 report
```

The report is written to `data/private/ticket_tracking_report.json` and printed
to the terminal. Its `by_market_side` section reports settled, won, lost, push,
and void legs; hit rate uses only decisive WON/LOST outcomes. When recorded
model probabilities are available, it also reports their mean and Brier score
against decisive outcomes. Pushes, voids, pending legs, and legs without a
recorded probability are excluded from the corresponding denominators.

This is retrospective tracking only. It does not estimate future probabilities,
calculate parlay probabilities, change model parameters, publish private ticket
data to GitHub Actions, or authorize wagers. The report always retains
`betting_status: NO_BET`.

