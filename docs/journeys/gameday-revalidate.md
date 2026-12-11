# Journey: Game-day revalidate

| | |
|---|---|
| Priority | Critical |
| User | Operator |
| Frequency | Sundays, inside 4 hours of kickoff |

> A badge went red. I want one pull, then either green or a banner that still says do not act.

## Steps
1. On `/workflow`, a kind inside the 4-hour window shows the tighter limit (odds 10 minutes, injuries 15).
2. Revalidate now is disabled while the GitHub run is starting, then says it started.
3. The password gate is the same one as the rest of workflow.
4. If the pull fails, the previous card stays. Nothing is half-replaced.

## Errors
- Odds or DraftKings blocked on the network: the run logs the soft failure. The banner stays up.

## Checks
- Freshness tone tests at the exact minute boundary.
- The button lives on the workflow page and calls `agent.yml`, not a browser-side fetch of the odds API.
