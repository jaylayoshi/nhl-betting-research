# Four-ticket daily research framework

## Purpose

The daily research workflow may evaluate four separate ticket concepts: LOW, MEDIUM, HIGH, and MOONSHOT. These are research categories, not promises that four wagers will be available. Every category may return `NO_BET`.

The system's objective is to identify evidence-supported opportunities and measure results honestly. It must not force selections, chase losses, or claim that any ticket is likely to win merely because it fits a category.

## Ticket categories

| Category | Intended size | Risk posture | Purpose |
|---|---:|---|---|
| LOW | 2–3 legs | Most conservative of the four | Prioritize individually well-supported legs and a defensible combined probability. |
| MEDIUM | 3–4 legs | Moderate | Accept more combined risk only when the additional legs are justified. |
| HIGH | 5–8 legs | High | Seek a larger payout while retaining evidence and correlation controls. |
| MOONSHOT | Flexible | Extremely high | Explore a deliberately long-odds combination; a tiny optional stake is a user decision, never a system assumption. |

Leg counts are guides, not quotas. A ticket may contain fewer legs or be withheld when the evidence does not support the target category. The system must never add a weak leg merely to reach a minimum or maximum count.

## Strict separation of MOONSHOT

MOONSHOT is an independent research lane.

- Moonshot candidate selection, thresholds, scoring, and payout targets must not alter the candidate pool, ranking, thresholds, or eligibility of LOW, MEDIUM, or HIGH.
- Main-ticket candidates must be evaluated without reading Moonshot selections or Moonshot-specific settings.
- A leg may independently qualify for a main ticket, but its appearance in a Moonshot must not improve or reduce its main-ticket score.
- Moonshot legs must pass the same identity, source, timestamp, market-integrity, and evidence checks as other candidates. The category permits lower probability and higher payout; it does not permit fabricated data or unsupported markets.
- Report Moonshot probability and estimated payout separately, with a clear low-probability warning. Do not describe a long price as value unless model calibration and market comparison support that conclusion.
- Track Moonshot results separately from the three main categories. Never combine their performance statistics.

## Candidate and market requirements

1. Use exact player, game, market, line, side, and event-start identity.
2. Preserve source sportsbook, observed quote time, collection time, and quote freshness.
3. Compare the best observed eligible market price with the model's probability and fair price.
4. Keep source-book prices distinct from the user's manually checked Bet365 price. A quote from another sportsbook is market evidence, not a Bet365 offer.
5. The user may manually verify the actual Bet365 line and price before placing a wager and record the accepted price in the private ticket tracker.
6. Never infer a missing line, price, player status, lineup, injury, goalie start, or timestamp.
7. Account for dependence between legs. Do not multiply individual probabilities as if legs were independent unless a validated dependence method justifies it.
8. A positive model edge or expected-value calculation is not, by itself, authorization to bet.

## Supported-market discipline

The architecture should be market-agnostic, but production eligibility must remain market-specific and evidence-based.

At the time this framework is introduced, prospective probability generation and market comparison are limited to supported player shots-on-goal targets. The market collector also captures goalie-saves quotes, but a quote alone is not a validated goalie-saves forecast. Other prop markets may be researched and added only after their data definitions, historical labels, prospective features, calibration, out-of-sample evaluation, and market mappings are implemented and audited.

Do not let MOONSHOT bypass this rule. A high payout is not a reason to use an unvalidated model or unsupported market.

## Output contract

For each category, the daily report should show:

- category and status: `QUALIFIED_FOR_REVIEW`, `NO_BET`, or a specific data/model failure state;
- leg identity, market, line, side, and source-book quote;
- quote timestamp and freshness;
- model probability, market no-vig probability when available, fair odds, and estimated value where valid;
- key evidence and unresolved uncertainties;
- correlation/dependence assessment and combined-ticket probability only when methodologically supported;
- clear statement that Bet365 price must be checked manually;
- recommendation identifier for audit and later outcome tracking.

The system must distinguish a research candidate from a user-placed ticket. It must never claim a wager was placed.

## Release gates

No automated ticket construction should be enabled until:

- prospective predictions are genuinely available before the relevant market observation and event start;
- candidate and market rows match exact event/player/line identity;
- quote freshness and complete two-way market requirements are enforced;
- each supported market has suitable calibration and chronological out-of-sample evaluation;
- parlay dependence is addressed or the combined probability is withheld;
- ticket construction is deterministic, auditable, and covered by tests;
- LOW/MEDIUM/HIGH isolation from MOONSHOT is explicitly tested;
- the final report retains `NO_BET` whenever any required gate is unmet.

## Responsible-use boundary

The system provides research and recordkeeping, not guaranteed outcomes. Any stake is the user's independent choice. Moonshot tracking may be hypothetical on days when no wager is placed. Never recommend increasing stakes to recover losses or imply that repeated small long-shot bets create a reliable return.
