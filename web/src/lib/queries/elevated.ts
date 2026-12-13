import { cached, RUN_TTL, weekTag } from "@/lib/cache";
import { sql } from "@/lib/db";

export type ElevatedInfo = { reason: string; depthAsOf: string | null };

export type DepthRow = {
  team: string;
  position: string;
  player_id: string;
  depth_rank: number;
  full_name: string | null;
  dt: string | null;
};

/** Pure elevation join: depth rank >= 2 with every same-team/position player above them out/doubtful/ir. */
export function computeElevated(
  depth: DepthRow[],
  outIds: ReadonlySet<string>,
): Map<string, ElevatedInfo> {
  if (depth.length === 0 || outIds.size === 0) return new Map();

  const byTeamPos = new Map<string, DepthRow[]>();
  for (const row of depth) {
    const key = `${row.team}\0${row.position}`;
    const list = byTeamPos.get(key);
    if (list) list.push(row);
    else byTeamPos.set(key, [row]);
  }

  type Acc = {
    allAboveOut: boolean;
    depthAsOf: string | null;
    starterName: string | null;
    starterPos: string | null;
  };
  const accByPlayer = new Map<string, Acc>();

  for (const group of byTeamPos.values()) {
    for (const d of group) {
      if (d.depth_rank < 2) continue;
      for (const above of group) {
        if (above.depth_rank >= d.depth_rank) continue;
        let acc = accByPlayer.get(d.player_id);
        if (!acc) {
          acc = { allAboveOut: true, depthAsOf: null, starterName: null, starterPos: null };
          accByPlayer.set(d.player_id, acc);
        }
        if (!outIds.has(above.player_id)) {
          acc.allAboveOut = false;
        }
        if (d.dt != null && (acc.depthAsOf == null || d.dt < acc.depthAsOf)) {
          acc.depthAsOf = d.dt;
        }
        if (above.depth_rank === 1) {
          if (above.full_name != null && (acc.starterName == null || above.full_name < acc.starterName)) {
            acc.starterName = above.full_name;
          }
          if (acc.starterPos == null || above.position < acc.starterPos) {
            acc.starterPos = above.position;
          }
        }
      }
    }
  }

  const out = new Map<string, ElevatedInfo>();
  for (const [playerId, acc] of accByPlayer) {
    if (!acc.allAboveOut) continue;
    const pos = acc.starterPos ?? "POS";
    const name = acc.starterName ?? "starter";
    out.set(playerId, {
      reason: `${pos}1 ${name} out`,
      depthAsOf: acc.depthAsOf,
    });
  }
  return out;
}

async function depthSnapshotQuery(season: number, week: number): Promise<DepthRow[]> {
  const rows = await sql()`
    with snap as (
      select d.dt
      from raw.depth_charts d
      where d.season = ${season} and d.week is null
        and d.dt < (((select min(gameday) from raw.schedules where season = ${season} and week = ${week}) + 1)::timestamp at time zone 'UTC')
      order by d.dt desc
      limit 1
    ),
    weekly as (
      select club_code, max(week) as week from raw.depth_charts
      where season = ${season} and week is not null and week <= ${week}
      group by club_code
    )
    select d.club_code as team,
           case d.depth_position when 'FB' then 'RB' when 'HB' then 'RB' else d.depth_position end as position,
           d.gsis_id as player_id, d.depth_team::int as depth_rank, d.full_name,
           d.dt::text as dt
    from raw.depth_charts d
    join snap on snap.dt is not null and snap.dt = d.dt
    where d.season = ${season} and d.week is null and d.gsis_id is not null and d.depth_team is not null
    union all
    select d.club_code as team,
           case d.depth_position when 'FB' then 'RB' when 'HB' then 'RB' else d.depth_position end as position,
           d.gsis_id as player_id, d.depth_team::int as depth_rank, d.full_name,
           null::text as dt
    from raw.depth_charts d
    join weekly w on w.club_code = d.club_code and w.week = d.week
    where d.season = ${season} and d.gsis_id is not null and d.depth_team is not null
      and not exists (select 1 from snap where dt is not null)`;
  return rows
    .filter((r) => r.team != null && r.position != null && r.player_id != null && r.depth_rank != null)
    .map((r) => ({
      team: String(r.team),
      position: String(r.position),
      player_id: String(r.player_id),
      depth_rank: Number(r.depth_rank),
      full_name: r.full_name != null ? String(r.full_name) : null,
      dt: r.dt != null ? String(r.dt) : null,
    }));
}

async function depthSnapshot(season: number, week: number): Promise<DepthRow[]> {
  return (
    (await cached(["depthSnapshot", season, week], () => depthSnapshotQuery(season, week), {
      tags: [weekTag(season, week)],
      revalidate: RUN_TTL,
    })) ?? []
  );
}

/** Live out/doubtful/ir player ids for the week. Never cached so injury updates show immediately. */
async function outOverrideIds(season: number, week: number): Promise<Set<string>> {
  const rows = await sql()`
    select player_id
    from raw.player_overrides
    where season = ${season} and week = ${week}
      and status in ('out', 'doubtful', 'ir')`;
  return new Set(rows.map((r) => String(r.player_id)));
}

/** Depth rank >= 2 and every teammate above is out/doubtful/ir this week. */
export async function elevatedByInjury(season: number, week: number): Promise<Map<string, ElevatedInfo>> {
  const [depth, outIds] = await Promise.all([
    depthSnapshot(season, week),
    outOverrideIds(season, week),
  ]);
  return computeElevated(depth, outIds);
}
