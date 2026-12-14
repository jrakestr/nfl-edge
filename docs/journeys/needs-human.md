# Journey: A person breaks a tie

| | |
|---|---|
| Priority | Critical |
| User | Operator |
| Frequency | When a spread gap or a debate stays inside 0.1 confidence |

> The model would not pick. I want the transcript, then keep or drop, and a log of what I did.

## Steps
1. The card row says Needs a person. Debate opens `/debate/[id]`.
2. Rounds are marked. Each line is a fact, projection, or opinion, with confidence as a number.
3. Keep or Drop is password-gated and starts `nfl-edge agent decide`. The old row is superseded. A new row is inserted.
4. `/audit` shows the before and after.

## Errors
- No transcript: the page says the item stays needs_human. It does not invent a winner.
- Locked workflow: the buttons are replaced by "Unlock workflow to decide".

## Checks
- `coordination.test.tsx` covers the debate link, the lock message, and the needs_human verdict line.
