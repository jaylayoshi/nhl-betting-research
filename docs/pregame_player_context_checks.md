# Pregame player context checks

## Purpose

Add a structured context-review stage to the initial pregame research checks. These signals can explain a player's situation or identify a narrative worth checking, but they are not proof of a performance effect and are not betting recommendations.

The first implementation is **research-only**. Context flags must not change model probabilities, candidate scores, eligibility, thresholds, ticket construction, or LOW/MEDIUM/HIGH results. They must not influence the independent MOONSHOT lane either. Any future use as predictive features requires a separately approved, pre-registered evaluation and out-of-sample evidence.

## Checks

### 1. Former-team / revenge-game context

Flag a player only when:
- a reliable source confirms the player was traded away from the opponent;
- the scheduled opponent is that former team; and
- this is the player's first game against that team since the trade, based on available game history.

Record player ID, former team ID, trade date, game ID/date, whether first meeting is verified, source URL, source publication time, and retrieval time.

Do not label a player a revenge-game candidate merely because the game is in a former home arena, the player previously played for the opponent, or the player was traded without confirming the matchup. Use a neutral label such as `FORMER_TEAM_FIRST_MEETING`; "revenge" is a narrative, not a measured emotion.

### 2. Recent new-child announcement ("dad bump")

Flag only a publicly confirmed announcement that the player recently became a parent. Use a configurable 30-day lookback initially, measured from the announcement/event date available from a reliable public source.

Record the public announcement/event date, source URL, publication time, retrieval time, and confidence/status. Do not infer pregnancy, birth, family status, or private circumstances from rumours, social speculation, or unrelated photographs. If the date or identity is unclear, mark `UNVERIFIED` and do not show it as a positive flag.

### 3. Birthday or recent wedding

- Birthday: compare the player's verified date of birth with the local calendar date of the scheduled game. Record the game venue's timezone used for the comparison.
- Wedding: flag a publicly confirmed marriage/wedding within a configurable 30-day lookback initially. Record the confirmed event date and source.

Do not infer a wedding from relationship rumours or private posts. A birthday or wedding flag is descriptive only; do not assume it improves performance.

### 4. Point-streak context (hot / cold)

Calculate from completed games strictly before the scheduled game:
- current consecutive games with at least one point;
- current consecutive games with zero points;
- points, goals, and assists over the last 5 and 10 games;
- the player's season per-game baseline for comparison;
- games played in each window and any missing-game/data-quality warnings.

Use exact definitions:
- `POINT_STREAK_ACTIVE`: one or more consecutive games with at least one point.
- `POINT_DROUGHT_ACTIVE`: one or more consecutive games with zero points.
- `RECENT_POINTS_ABOVE_BASELINE` / `RECENT_POINTS_BELOW_BASELINE`: last-5/last-10 points-per-game compared with the player's season-to-date points-per-game, only when the sample and denominator are valid.

Show the actual streak length and numbers. Do not apply arbitrary "hot" or "cold" labels based on a single game or incomplete data. Avoid double-counting these descriptive summaries as independent evidence when the existing recent-form features already contain the same games.

## Evidence and audit requirements

Every flag must include:
- stable player and game identity;
- flag type and explicit status (`CONFIRMED`, `UNVERIFIED`, `NOT_FOUND`, or `DATA_UNAVAILABLE`);
- source URL and source name for news-based claims;
- source publication/event date, retrieval timestamp, and relevant lookback window;
- concise evidence note and any uncertainty;
- whether the check was automated or manually reviewed.

A missing result is not proof that an event did not happen. Keep `NOT_FOUND` distinct from `DATA_UNAVAILABLE`. Do not turn unverified mentions into confirmed facts.

## Reporting and evaluation

Show these checks in a separate "Pregame context" section of the initial research report. Keep confirmed facts, unverified leads, and unavailable checks visibly distinct.

Initially, context flags are explanatory only and must not alter any betting output. Preserve a historical record so their incremental usefulness can later be tested using chronological, out-of-sample evaluation. Any future predictive use must compare against the existing baseline, control for overlapping recent-form information, account for sample size and multiple testing, and demonstrate repeatable improvement before activation.

No context flag overrides injury, lineup, participation, market-integrity, calibration, or other release gates. If evidence is missing or uncertain, report that uncertainty and retain the existing `NO_BET` behavior.
