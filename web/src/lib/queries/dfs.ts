import { cached, LINE_TTL, RUN_TTL, runTag, weekTag } from "@/lib/cache";
import { cache } from "react";
import { sql } from "@/lib/db";
import { settingsFromLineup, type DfsBuildSettings } from "@/lib/dfs-settings";
import type { SlateCorr } from "@/lib/optimize/stack-suggestions";
import {
  CorrPairSchema,
  DfsExposureSchema,
  DfsLineupSchema,
  type CorrPair,
  type DfsExposure,
  type DfsLineup,
} from "@/lib/types";

export function slateId(season: number, week: number, slate: string): string {
  return `${season}_${String(week).padStart(2, "0")}_${slate}`;
}

/** Distinct ingested slate keys for the week (main first). Not a hardcoded trio. */
export const slatesForWeek = cache(async (season: number, week: number, site: string): Promise<string[]> => {
  return (
    (await cached(["slatesForWeek", season, week, site], () => slatesForWeekQuery(season, week, site), {
      tags: [weekTag(season, week)],
      revalidate: LINE_TTL,
    })) ?? []
  );
});

async function slatesForWeekQuery(season: number, week: number, site: string): Promise<string[]> {
  const rows = await sql()`
    select slate from (
      select distinct substring(slate_id from '^[0-9]+_[0-9]+_(.+)$') as slate
      from raw.dk_salaries
      where site = ${site}
        and split_part(slate_id, '_', 1)::int = ${season}
        and split_part(slate_id, '_', 2)::int = ${week}
    ) s
    where slate is not null
    order by case when slate = 'main' then 0 else 1 end, slate`;
  return rows.map((r) => String(r.slate));
}

/** Distinct DK game_info strings for this slate (used to filter the week's games). */
export async function slateGameInfos(site: string, slateId: string): Promise<string[]> {
  const m = slateId.match(/^(\d{4})_(\d{1,2})_/);
  const tags = m ? [weekTag(Number(m[1]), Number(m[2])), `slate:${site}:${slateId}`] : [`slate:${site}:${slateId}`];
  return (
    (await cached(["slateGameInfos", site, slateId], () => slateGameInfosQuery(site, slateId), {
      tags,
      revalidate: LINE_TTL,
    })) ?? []
  );
}

async function slateGameInfosQuery(site: string, slateId: string): Promise<string[]> {
  const rows = await sql()`
    select distinct game_info
    from raw.dk_salaries
    where site = ${site} and slate_id = ${slateId} and game_info is not null`;
  return rows.map((r) => String(r.game_info));
}

export async function dfsLineups(runId: string, site: string, slateId: string): Promise<DfsLineup[]> {
  return (await dfsLineupsWithSettings(runId, site, slateId)).lineups;
}

/** Lineups plus the build settings stored on them, from one read of model.dfs_lineups. */
export async function dfsLineupsWithSettings(
  runId: string,
  site: string,
  slateId: string,
): Promise<{ lineups: DfsLineup[]; settings: DfsBuildSettings | null }> {
  const hit = await cached(
    ["dfsLineups", runId, site, slateId],
    () => dfsLineupsQuery(runId, site, slateId),
    { tags: [runTag(runId)], revalidate: RUN_TTL },
  );
  return hit ?? { lineups: [], settings: null };
}

async function dfsLineupsQuery(
  runId: string,
  site: string,
  slateId: string,
): Promise<{ lineups: DfsLineup[]; settings: DfsBuildSettings | null } | null> {
  const rows = await sql()`
    select lineup_id, salary_used, stack, construction,
           proj_fpts::float8 as proj_fpts,
           sim_win_pct::float8 as sim_win_pct,
           sim_roi::float8 as sim_roi,
           lineup
    from model.dfs_lineups
    where run_id = ${runId}::uuid and site = ${site} and slate_id = ${slateId}
    order by sim_win_pct desc nulls last, proj_fpts desc nulls last, lineup_id`;
  const settings = rows.length ? settingsFromLineup(rows[0]?.lineup) : null;
  const lineups = rows.map((r) => {
    const lu = (r.lineup ?? {}) as { players?: unknown };
    return DfsLineupSchema.parse({
      lineup_id: String(r.lineup_id),
      salary_used: r.salary_used ?? null,
      stack: r.stack ?? null,
      proj_fpts: r.proj_fpts ?? null,
      sim_win_pct: r.sim_win_pct ?? null,
      sim_roi: r.sim_roi ?? null,
      construction: r.construction ?? "mass",
      players: lu.players ?? [],
    });
  });
  if (lineups.length === 0) return null;
  return { lineups, settings };
}

export async function dfsSettings(
  runId: string,
  site: string,
  slateId: string,
): Promise<DfsBuildSettings | null> {
  const rows = await sql()`
    select lineup
    from model.dfs_lineups
    where run_id = ${runId}::uuid and site = ${site} and slate_id = ${slateId}
    limit 1`;
  return rows.length ? settingsFromLineup(rows[0]?.lineup) : null;
}

export async function dfsExposure(runId: string, site: string, slateId: string): Promise<DfsExposure[]> {
  return (
    (await cached(["dfsExposure", runId, site, slateId], () => dfsExposureQuery(runId, site, slateId), {
      tags: [runTag(runId)],
      revalidate: RUN_TTL,
    })) ?? []
  );
}

async function dfsExposureQuery(
  runId: string,
  site: string,
  slateId: string,
): Promise<DfsExposure[] | null> {
  const rows = await sql()`
    select e.player_id,
           coalesce(p.display_name, e.player_id) as name,
           coalesce(pp.team, s.team) as team,
           e.own_ours::float8 as own_ours,
           e.own_field_proj::float8 as own_field_proj,
           e.own_field_sim::float8 as own_field_sim,
           e.leverage::float8 as leverage
    from model.dfs_exposure e
    left join raw.players p on p.gsis_id = e.player_id
    left join model.proj_players pp on pp.run_id = e.run_id and pp.player_id = e.player_id
    left join (
      select distinct on (site, slate_id, player_id) site, slate_id, player_id, team
      from raw.dk_salaries
      where site = ${site} and slate_id = ${slateId}
      order by site, slate_id, player_id, (roster_position = 'FLEX') desc
    ) s
      on s.site = e.site and s.slate_id = e.slate_id and s.player_id = e.player_id
    where e.run_id = ${runId}::uuid and e.site = ${site} and e.slate_id = ${slateId}
    order by e.leverage desc nulls last, e.own_ours desc nulls last`;
  const parsed = rows.map((r) => DfsExposureSchema.parse(r));
  return parsed.length ? parsed : null;
}

/**
 * Minimum own_ours for the lineup-review correlation strip.
 * 2026 wk1 DK main: old sim_own>=0.2 CTE was 26–39 players (shifted field cols).
 * own_ours>=0.2 from the same 150 lineups is 13–15 (too tight).
 * own_ours>=0.07 is 27–31 on main / 29–31 on full — same band as that CTE.
 */
export const OURS_EXPOSED_MIN = 0.07;

/** Highest DK-point correlations among players we actually exposed. Display only. */
export async function stackCorrelations(
  runId: string,
  site: string,
  slateId: string,
): Promise<CorrPair[]> {
  const rows = await sql()`
    with exposed as (
      select player_id from model.dfs_exposure
      where run_id = ${runId}::uuid and site = ${site} and slate_id = ${slateId}
        and own_field_sim is not null
        and own_ours is not null and own_ours >= ${OURS_EXPOSED_MIN}
    )
    select coalesce(pa.display_name, c.player_id_a) as a,
           coalesce(pb.display_name, c.player_id_b) as b,
           c.corr_dk::float8 as corr
    from model.player_correlations c
    join exposed ea on ea.player_id = c.player_id_a
    join exposed eb on eb.player_id = c.player_id_b
    left join raw.players pa on pa.gsis_id = c.player_id_a
    left join raw.players pb on pb.gsis_id = c.player_id_b
    where c.run_id = ${runId}::uuid and c.corr_dk is not null
    order by c.corr_dk desc
    limit 8`;
  return rows.map((r) => CorrPairSchema.parse(r));
}

export async function salaryTeams(site: string, slateId: string): Promise<Record<string, string>> {
  const lookup = await salaryLookup(site, slateId);
  const out: Record<string, string> = {};
  for (const [name, row] of Object.entries(lookup)) out[name] = row.team;
  return out;
}

export type SalaryLookup = { team: string; position: string };

/** Name → team + real position. Prefers the non-FLEX roster row when DK duplicates a player. */
export type DkActual = {
  playerId: string | null;
  pts: number | null;
  state: "final" | "live" | "pending" | "dnp" | null;
  secsRemaining: number | null;
};

/** Salary id to this week's actual. Null playerId is an unmapped salary row. */
export async function slateActuals(
  season: number,
  week: number,
  site: string,
  slateId: string,
): Promise<{ byDkId: Record<string, DkActual>; updatedAt: string | null; stale: boolean }> {
  const [rows, staleRows] = await Promise.all([
    sql()`
      select distinct on (player_dk_id)
             player_dk_id, s.player_id, a.dk_pts::float8 as dk_pts, a.state,
             a.secs_remaining, a.updated_at
      from raw.dk_salaries s
      left join model.slate_actuals a
        on a.season = ${season} and a.week = ${week} and a.player_id = s.player_id
      where s.site = ${site} and s.slate_id = ${slateId} and s.player_dk_id is not null
      order by player_dk_id`,
    sql()`
      select bool_or(stale) as stale
      from raw.live_games
      where season = ${season} and week = ${week}`,
  ]);
  const byDkId: Record<string, DkActual> = {};
  let updatedAt: string | null = null;
  for (const r of rows) {
    if (!r.player_dk_id) continue;
    const stamp = r.updated_at ? new Date(r.updated_at as string | Date).toISOString() : null;
    if (stamp && (updatedAt == null || stamp > updatedAt)) updatedAt = stamp;
    byDkId[String(r.player_dk_id)] = {
      playerId: r.player_id != null ? String(r.player_id) : null,
      pts: r.dk_pts == null ? null : Number(r.dk_pts),
      state: r.state != null ? (String(r.state) as DkActual["state"]) : null,
      secsRemaining: r.secs_remaining == null ? null : Number(r.secs_remaining),
    };
  }
  return { byDkId, updatedAt, stale: Boolean(staleRows[0]?.stale) };
}

/** Every DraftKings name on any slate this week. Used to tell Jakobi Meyers from Dohnte Meyers. */
export async function dkPlayerNames(site: string, season: number, week: number): Promise<string[]> {
  const like = `${slateId(season, week, "")}%`;
  const rows = await sql()`
    select distinct on (lower(name)) name
    from raw.dk_salaries
    where site = ${site} and slate_id like ${like} and name is not null
    order by lower(name)`;
  return rows.flatMap((r) => (r.name ? [String(r.name)] : []));
}

export async function salaryLookup(site: string, slateId: string): Promise<Record<string, SalaryLookup>> {
  const rows = await sql()`
    select distinct on (lower(name)) name, team, position
    from raw.dk_salaries
    where site = ${site} and slate_id = ${slateId} and name is not null
    order by lower(name), case when roster_position = 'FLEX' then 1 else 0 end`;
  const out: Record<string, SalaryLookup> = {};
  for (const r of rows) {
    if (!r.name) continue;
    out[String(r.name).toLowerCase()] = {
      team: r.team != null ? String(r.team) : "",
      position: r.position != null ? String(r.position) : "",
    };
  }
  return out;
}

/** Same-game pairs where both endpoints are on this slate. One-way storage; caller resolves either column. */
export async function slateCorrelations(runId: string, playerIds: string[]): Promise<SlateCorr[]> {
  if (playerIds.length === 0) return [];
  const ids = [...playerIds].sort();
  return (
    (await cached(["slateCorrelations", runId, ids.join(",")], () => slateCorrelationsQuery(runId, ids), {
      tags: [runTag(runId)],
      revalidate: RUN_TTL,
    })) ?? []
  );
}

async function slateCorrelationsQuery(runId: string, playerIds: string[]): Promise<SlateCorr[]> {
  const rows = await sql()`
    select c.player_id_a, c.player_id_b, c.corr_dk::float8 as corr_dk
    from model.player_correlations c
    where c.run_id = ${runId}::uuid
      and c.corr_dk is not null
      and c.player_id_a = any(${playerIds})
      and c.player_id_b = any(${playerIds})`;
  return rows.map((r) => ({
    player_id_a: String(r.player_id_a),
    player_id_b: String(r.player_id_b),
    corr_dk: Number(r.corr_dk),
  }));
}

export function salaryPositions(lookup: Record<string, SalaryLookup>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [name, row] of Object.entries(lookup)) {
    if (row.position) out[name] = row.position;
  }
  return out;
}

/** DK salary id → gsis / DST id for this slate. */
export async function dkPlayerIds(site: string, slateId: string): Promise<Record<string, string>> {
  const rows = await sql()`
    select player_dk_id, player_id
    from raw.dk_salaries
    where site = ${site} and slate_id = ${slateId}
      and player_dk_id is not null and player_id is not null`;
  const out: Record<string, string> = {};
  for (const r of rows) out[String(r.player_dk_id)] = String(r.player_id);
  return out;
}

/** Floor (stat_summary p10) and our DK mean, keyed by player_id. */
export async function playerPickFacts(runId: string): Promise<{
  p10: Record<string, number>;
  ours: Record<string, number>;
}> {
  const rows = await sql()`
    select player_id,
           (stat_summary -> 'fpts_ppr' ->> 'p10')::float8 as p10,
           fpts_dk_mean::float8 as ours
    from model.proj_players
    where run_id = ${runId}::uuid`;
  const p10: Record<string, number> = {};
  const ours: Record<string, number> = {};
  for (const r of rows) {
    if (r.player_id == null) continue;
    const id = String(r.player_id);
    if (r.p10 != null) p10[id] = Number(r.p10);
    if (r.ours != null) ours[id] = Number(r.ours);
  }
  return { p10, ours };
}
