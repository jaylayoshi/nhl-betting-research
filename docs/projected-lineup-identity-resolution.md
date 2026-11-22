# Projected lineup identity resolution

The game-day lineup monitor now joins NHL.com projected-lineup candidates to
official NHL gamecenter `rosterSpots` observations using an exact composite key:

- NHL game ID
- team abbreviation
- full player name (Unicode NFKC normalization, case-insensitive, whitespace normalized)

No fuzzy, partial-name, roster-wide, or cross-game matching is performed. A unique
match adds the NHL player ID and source-listed position to a separate resolved
candidate file. Ambiguous and unmatched rows remain unresolved.

Outputs:

- `nhl_projected_lineup_resolved.csv`
- `nhl_projected_lineup_identity_report.json`

## Critical distinction

An exact roster match establishes identity consistency only. It does not establish
that the player will dress, participate, or start in goal. Every output row retains
`participation_status=EXPECTED`, including goalies. The NHL rosterSpots source is
not treated as a final dressed lineup.

The resolved output is staging-only. It is not appended to the permanent evidence
ledger, does not bypass human review, and is not passed as confirmed participation
to the prospective SOG eligibility gate. `NO_BET` remains the default.
