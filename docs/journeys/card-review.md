# Journey: Morning card review

| | |
|---|---|
| Priority | Critical |
| User | Operator, returning |
| Frequency | Daily |
| Success | Act or explicitly not-act in under two minutes |

> I want today's bets and lineups, proven fresh, so I can act without opening four other pages.

## Preconditions
- A sim run exists for the week.
- `nfl-edge agent run` has written `ops.agent_card`, or the page says the migration is missing.

## Steps
1. Open `/card`. Freshness badges show each kind and its age in minutes. A green badge still has the age text.
2. If any kind is past its limit, the STALE banner is visible and names the kind. Do not export or bet from that card.
3. Published bets show the pick, edge, quarter-Kelly, and flat stake. A debate link is at most one click away.
4. Withheld rows stay collapsed under a count, each with a reason.

## Errors
- Migration missing: the page says so. It does not render an empty card as if the week were clean.
- Game already started: the row is withheld, not deleted.

## Checks
- `web/src/lib/freshness.test.ts`
- `web/src/components/coordination/coordination.test.tsx`
