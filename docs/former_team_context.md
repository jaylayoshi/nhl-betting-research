# Former-team first-meeting context

## Purpose and safety

The `nhl_research.former_team_context` report identifies a scheduled matchup against a player's former team after a confirmed trade. Its neutral flag is `FORMER_TEAM_FIRST_MEETING`; it does not infer a player's emotions or motivation.

This is descriptive research only. It must not affect model probabilities, candidate eligibility, scores, thresholds, ticket construction, or LOW/MEDIUM/HIGH/MOONSHOT. The report always retains `betting_status: NO_BET`.

## Evidence intake

The manually reviewed ledger is `data/market/player_trade_events.csv`. It starts as a header-only template. Each populated row requires:

- NHL player ID and former/new team abbreviations;
- trade date;
- `review_status` of `CONFIRMED` or `UNVERIFIED`;
- source name and HTTPS source URL;
- source publication and retrieval timestamps in UTC;
- a concise evidence note.

Only `CONFIRMED` trade rows can produce a positive flag. Do not enter rumours or inferred transactions as confirmed. Keep separate rows for separate trades.

## First-meeting rule

For each scheduled player row, the checker requires a matching player ID, current team, and opponent/former team. It then checks archived boxscore-derived game history for any earlier game between those two teams strictly after the trade date and before the scheduled game date.

- `CONFIRMED` + `FORMER_TEAM_FIRST_MEETING`: reviewed trade evidence, archive starts on or before the trade date, and no earlier team matchup was found.
- `NOT_FIRST_MEETING`: one or more earlier archived team matchups were found.
- `UNVERIFIED`: trade evidence has not passed review.
- `NOT_FOUND`: no matching trade row exists.
- `DATA_UNAVAILABLE`: archived history starts after the trade date, so the first meeting cannot be established.

The history check is based on game-level team pairs inferred from all player rows, not on whether the traded player personally appeared in the earlier game. Archive completeness still matters: missing historical boxscores can hide an earlier matchup. Review archive coverage before treating a positive flag as reliable.

## Run

Supply a scheduled-player CSV with columns `game_id,game_date,player_id,player_name,team_abbrev,opponent_abbrev`. Then run:

```bash
PYTHONPATH=src python -m nhl_research.former_team_context \
  --trades data/market/player_trade_events.csv \
  --slate data/market/pregame_player_slate.csv \
  --history data/processed/player_games.csv \
  --output data/processed/former_team_context.csv \
  --report data/processed/former_team_context_report.json
```

The scheduled slate must represent the upcoming player/game identities supplied by the pregame workflow. The checker validates evidence and identity; it does not discover trades, collect news, infer a roster, or create predictions.
