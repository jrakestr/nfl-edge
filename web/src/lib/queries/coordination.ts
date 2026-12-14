import { sql } from "@/lib/db";

export type FreshnessRow = { kind: string; ageMin: number | null; fetchedAt: string | null };

export type FreshnessSnapshot = {
  missing: boolean;
  gameDay: boolean;
  rows: FreshnessRow[];
};

function missingRelation(error: unknown): boolean {
  const code = (error as { code?: string }).code;
  return code === "42P01" || code === "42703";
}

/** Latest pull age per kind, plus whether a kickoff is inside 4 hours. */
export async function freshnessSnapshot(season: number, week: number): Promise<FreshnessSnapshot> {
  try {
    const [rows, day] = await Promise.all([
      sql()`
        select kind, fetched_at, age_min::float8 as age_min
        from ops.data_freshness
        order by kind`,
      sql()`
        select exists (
          select 1 from raw.schedules
          where season = ${season} and week = ${week} and coalesce(game_type, '') <> 'PRE'
            and abs(extract(epoch from (
              ((gameday::timestamp + coalesce(nullif(btrim(gametime), '')::time, time '23:59'))
                at time zone 'America/New_York') - now()
            ))) <= 4 * 3600
        ) as game_day`,
    ]);
    return {
      missing: false,
      gameDay: Boolean(day[0]?.game_day),
      rows: rows.map((r) => ({
        kind: String(r.kind),
        ageMin: r.age_min == null ? null : Number(r.age_min),
        fetchedAt: r.fetched_at ? new Date(r.fetched_at).toISOString() : null,
      })),
    };
  } catch (error) {
    if (missingRelation(error)) return { missing: true, gameDay: false, rows: [] };
    throw error;
  }
}

export type CardItem = {
  id: string;
  kind: "bet" | "lineup";
  status: string;
  slate: string | null;
  orchestrationId: string | null;
  gameId: string | null;
  refKey: string;
  payload: Record<string, unknown>;
  basis: Record<string, unknown>;
  reason: string | null;
  confidence: number | null;
  runId: string | null;
  outcome: number | null;
  pnl: number | null;
  clvPoints: number | null;
  actualFpts: number | null;
  quoteChanged?: boolean;
  createdAt: string;
};

export async function cardItems(season: number, week: number): Promise<CardItem[] | null> {
  try {
    const rows = await sql()`
      select id::text as id, kind, status, slate, orchestration_run_id, game_id, ref_key, payload, basis, reason,
             confidence::float8 as confidence, run_id::text as run_id,
             outcome, pnl::float8 as pnl, clv_points::float8 as clv_points,
             actual_fpts::float8 as actual_fpts, created_at,
             kind='bet' and status in ('published','needs_human') and graded_at is null
             and not exists (
               select 1 from model.market_lines_latest m where m.game_id=c.game_id
                 and m.id::text=c.payload->>'market_line_id'
             ) as quote_changed
      from ops.agent_card c
      where season = ${season} and week = ${week} and status <> 'superseded'
      order by kind, ref_key`;
    return rows.map((r) => ({
      id: String(r.id),
      kind: r.kind === "lineup" ? "lineup" : "bet",
      status: String(r.status),
      slate: r.slate ?? null,
      orchestrationId: r.orchestration_run_id ?? null,
      gameId: r.game_id ?? null,
      refKey: String(r.ref_key),
      payload: (r.payload ?? {}) as Record<string, unknown>,
      basis: (r.basis ?? {}) as Record<string, unknown>,
      reason: r.reason ?? null,
      confidence: r.confidence == null ? null : Number(r.confidence),
      runId: r.run_id ?? null,
      outcome: r.outcome == null ? null : Number(r.outcome),
      pnl: r.pnl == null ? null : Number(r.pnl),
      clvPoints: r.clv_points == null ? null : Number(r.clv_points),
      actualFpts: r.actual_fpts == null ? null : Number(r.actual_fpts),
      quoteChanged: r.quote_changed,
      createdAt: new Date(r.created_at).toISOString(),
    }));
  } catch (error) {
    if (missingRelation(error)) return null;
    throw error;
  }
}

export type AuditEvent = {
  id: number;
  debateId?: string | null;
  sources?: unknown[];
  gameId: string | null;
  playerId: string | null;
  actor: string;
  type: string;
  before: unknown;
  after: unknown;
  reason: string | null;
  createdAt: string;
};

export async function auditEvents(
  season: number,
  week: number,
  gameId: string | null,
  playerId: string | null = null,
): Promise<AuditEvent[] | null> {
  try {
    const rows = await sql()`
      select id::int as id, game_id, player_id, debate_id, dataset_refs, actor, type, before, after, reason, created_at
      from ops.event_log
      where season = ${season} and week = ${week}
        and (${gameId}::text is null or game_id = ${gameId})
        and (${playerId}::text is null or player_id = ${playerId}
          or (before->'payload'->'player_ids') ? ${playerId}::text
          or (after->'payload'->'player_ids') ? ${playerId}::text)
      order by created_at desc, id desc
      limit 200`;
    return rows.map((r) => ({
      id: Number(r.id),
      gameId: r.game_id ?? null,
      playerId: r.player_id ?? null,
      debateId: r.debate_id ?? null,
      sources: Array.isArray(r.dataset_refs) ? r.dataset_refs : [],
      actor: String(r.actor),
      type: String(r.type),
      before: r.before ?? null,
      after: r.after ?? null,
      reason: r.reason ?? null,
      createdAt: new Date(r.created_at).toISOString(),
    }));
  } catch (error) {
    if (missingRelation(error)) return null;
    throw error;
  }
}

export type DebateMessage = {
  id: number;
  agent: string;
  claimType: string;
  content: string;
  basis: unknown;
  confidence: number | null;
  round: number;
  createdAt: string;
};

export async function debateVerdict(id: string): Promise<string | null> {
  try {
    const [row] = await sql()`
      select after->>'status' as status, after->>'winner' as winner, reason
      from ops.event_log where debate_id=${id}::uuid and type in ('debate_resolved','human_decision')
      order by id desc limit 1`;
    return row ? [row.status, row.winner, row.reason].filter(Boolean).join(" · ") : null;
  } catch (error) {
    if (missingRelation(error)) return null;
    throw error;
  }
}

export type GradeSummary = Record<string, number | null>;

export async function cardGrades(season: number, week: number): Promise<GradeSummary | null> {
  try {
    const [row] = await sql()`
      select after from ops.event_log
      where season=${season} and week=${week} and type='card_graded' and run_id is null
      order by id desc limit 1`;
    return row?.after ?? null;
  } catch (error) {
    if (missingRelation(error)) return null;
    throw error;
  }
}

export async function debateThread(debateId: string): Promise<DebateMessage[] | null> {
  try {
    const rows = await sql()`
      select id::int as id, agent, claim_type, content, basis,
             confidence::float8 as confidence, round, created_at
      from ops.debate_messages
      where debate_id = ${debateId}::uuid
      order by round, id`;
    return rows.map((r) => ({
      id: Number(r.id),
      agent: String(r.agent),
      claimType: String(r.claim_type),
      content: String(r.content),
      basis: r.basis ?? [],
      confidence: r.confidence == null ? null : Number(r.confidence),
      round: Number(r.round),
      createdAt: new Date(r.created_at).toISOString(),
    }));
  } catch (error) {
    if (missingRelation(error)) return null;
    throw error;
  }
}
