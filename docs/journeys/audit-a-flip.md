# Journey: Why a pick disappeared

| | |
|---|---|
| Priority | Common |
| User | Operator |
| Frequency | After a re-sim or an inactive |

> PHI +5.5 was on the card this morning. I want the reason, not a blank row.

## Steps
1. Open `/audit?week=14&game=2026_14_PHI_WAS` (the `game` query filters the log).
2. The sentence is the reason. The next line is published → withheld.
3. The actor and the game id are on the row.

## Errors
- No rows: the page says there are no conclusion changes. It does not reuse an older week's log.

## Checks
- `EventTimeline` renders reason, then before, then after.
