# Journey: Edges that must not become a guess

| | |
|---|---|
| Priority | High |
| User | Operator |

## Kickoff already passed
The bet is withheld with "game already started". It is not graded as a new pick.

## FantasyPros missing
Adjusted is blank. A leverage backtest variant that needs FantasyPros as the market number is skipped, not filled with the sim.

## Debate budget
Three rounds is the cap. A confidence gap under 0.1, or a stale basis nobody rebutted, is `needs_human`.

## Stale after one revalidation
`nfl-edge agent run` pulls odds and injury status a second time. If the age is still over the limit, the card status is `stale_inputs` and every candidate is withheld. Lines and DFS for that pass do not publish.

## Checks
- `tests/test_agents.py` covers the threshold, the single revalidation, the flip, the tie, and the veto.
