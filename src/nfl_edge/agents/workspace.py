"""Append-only writes and the task lease. Agents only write rows they own."""
from __future__ import annotations

import json
from typing import Any

LEASE_MINUTES = 10


def _returning(cursor, query: str, params: tuple):
    if cursor is None:
        from ..db import conn

        with conn() as c, c.cursor() as cur:
            return _returning(cur, query, params)
    cursor.execute(query, params)
    return cursor.fetchone()[0]

# Pending work, or a claim whose 10-minute lease has expired. One row, locked.
CLAIM_SQL = """
update ops.agent_tasks t
set status = 'claimed',
    owner_agent = %s,
    lease_expires_at = now() + interval '10 minutes'
where t.id = (
  select id from ops.agent_tasks
  where status = 'pending'
     or (status = 'claimed' and lease_expires_at < now())
  order by created_at
  for update skip locked
  limit 1
)
returning id::text as id, run_id::text as run_id, intent, scope, status, owner_agent
"""


def claim_task(agent: str) -> dict[str, Any] | None:
    """Atomic claim. None when nothing is waiting."""
    from ..db import read_sql

    df = read_sql(CLAIM_SQL, (agent,))
    if df.is_empty():
        return None
    return df.row(0, named=True)


def post_task(run_id: str, intent: str, scope: dict, *, owner: str | None = None) -> str:
    from ..db import read_sql

    status = "claimed" if owner else "pending"
    df = read_sql(
        """
        insert into ops.agent_tasks (run_id, intent, scope, status, owner_agent, lease_expires_at)
        values (%s::uuid, %s, %s::jsonb, %s, %s,
                case when %s::text is null then null else now() + interval '10 minutes' end)
        returning id::text as id
        """,
        (run_id, intent, json.dumps(scope), status, owner, owner),
    )
    return str(df[0, "id"])


def finish_task(task_id: str, agent: str, status: str = "done") -> None:
    from ..db import execute

    if status not in ("done", "failed", "blocked"):
        raise ValueError(f"bad task status {status}")
    n = execute(
        """
        update ops.agent_tasks
        set status = %s, completed_at = now()
        where id = %s::uuid and owner_agent = %s
        """,
        (status, task_id, agent),
    )
    if n != 1:
        raise PermissionError(f"{agent} does not own task {task_id}")


def log_event(
    *,
    actor: str,
    type: str,
    reason: str,
    before: dict | None = None,
    after: dict | None = None,
    run_id: str | None = None,
    season: int | None = None,
    week: int | None = None,
    game_id: str | None = None,
    player_id: str | None = None,
    debate_id: str | None = None,
    dataset_refs: list | None = None,
    cursor=None,
) -> int:
    return _returning(
        cursor,
        """
        insert into ops.event_log
          (run_id, season, week, game_id, player_id, debate_id, actor, type,
           before, after, reason, dataset_refs)
        values (%s::uuid, %s, %s, %s, %s, %s::uuid, %s, %s,
                %s::jsonb, %s::jsonb, %s, %s::jsonb)
        returning id
        """,
        (
            run_id, season, week, game_id, player_id, debate_id, actor, type,
            json.dumps(before) if before is not None else None,
            json.dumps(after) if after is not None else None,
            reason,
            json.dumps(dataset_refs or []),
        ),
    )


def insert_card_row(row: dict[str, Any], *, cursor=None) -> str:
    """Insert one card version. Caller sets status; payload is never updated later."""
    owner = row.get("owner_agent") or "orchestrator"
    if owner != "orchestrator":
        raise PermissionError("only the orchestrator writes the card")
    return _returning(
        cursor,
        """
        insert into ops.agent_card
          (season, week, kind, status, supersedes_id, run_id, orchestration_run_id,
           slate, game_id, ref_key, payload, basis, confidence, reason, owner_agent)
        values (%s, %s, %s, %s, %s::uuid, %s::uuid, %s::uuid,
                %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
        returning id::text as id
        """,
        (
            row["season"], row["week"], row["kind"], row["status"], row.get("supersedes_id"),
            row.get("run_id"), row.get("orchestration_run_id"), row.get("slate"),
            row.get("game_id"), row["ref_key"],
            json.dumps(row["payload"]), json.dumps(row.get("basis") or {}),
            row.get("confidence"), row.get("reason"), owner,
        ),
    )


def supersede_card(card_id: str, *, cursor=None) -> None:
    """Mark a live row superseded. Payload stays. The partial unique index then allows the new row."""
    from ..db import execute

    run = execute if cursor is None else cursor.execute
    run(
        """
        update ops.agent_card set status = 'superseded'
        where id = %s::uuid and status <> 'superseded'
        """,
        (card_id,),
    )
