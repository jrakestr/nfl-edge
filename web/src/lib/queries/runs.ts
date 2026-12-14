import { cache } from "react";
import { cached, LINE_TTL, RUN_TTL, weekTag } from "@/lib/cache";
import { DEFAULT_WEEK } from "@/lib/config";
import { sql } from "@/lib/db";
import { RunRowSchema, WeekRunsSchema, type RunRow, type WeekRuns } from "@/lib/types";

const RUNS_LIST_TTL = 30;

/** A run plus how many proj_games rows it wrote. Used to skip a partial Sunday sim. */
export type RunWithCount = RunRow & { n_games: number; n_player_games: number; draws_pruned: boolean };

/** Lineups/Optimize: n_lineups is for one site+slate. */
export type RunWithLineups = RunWithCount & { n_lineups: number };

/** Weeks of a season that have at least one sim run, newest week first. */
export async function weeksWithRuns(season: number): Promise<WeekRuns[]> {
  const rows = await sql()`
    select distinct on (week) week, run_id as newest_run_id, created_at,
           count(*) over (partition by week)::int as runs
    from model.sim_runs
    where season = ${season}
    order by week desc, created_at desc`;
  return rows.map((r) => WeekRunsSchema.parse(r));
}

/** REG weeks on the schedule, newest first. The week switcher uses this, not sim_runs. */
export async function weeksWithSchedule(season: number): Promise<number[]> {
  return (
    (await cached(["weeksWithSchedule", season], () => weeksWithScheduleQuery(season), {
      tags: [`season:${season}`],
      revalidate: RUN_TTL,
    })) ?? []
  );
}

async function weeksWithScheduleQuery(season: number): Promise<number[]> {
  const rows = await sql()`
    select distinct week from raw.schedules
    where season = ${season} and game_type = 'REG'
    order by week desc`;
  return rows.map((r) => Number(r.week));
}

/** Lowest REG week that still has a game with a null result. */
export async function currentWeek(season: number): Promise<number | null> {
  const rows = await sql()`
    select min(week)::int as week
    from raw.schedules
    where season = ${season} and game_type = 'REG' and result is null`;
  return rows[0]?.week ?? null;
}

/** Newest week with a run, or null when the season has none yet. */
export async function newestWeek(season: number): Promise<number | null> {
  const rows = await sql()`select max(week)::int as week from model.sim_runs where season = ${season}`;
  return rows[0]?.week ?? null;
}

/** Open schedule week, else newest run week, else DEFAULT_WEEK. */
export function resolveDisplayWeek(
  current: number | null,
  newest: number | null,
  fallback: number = DEFAULT_WEEK,
): number {
  return current ?? newest ?? fallback;
}

async function displayWeekQuery(season: number): Promise<number> {
  const [current, newest] = await Promise.all([currentWeek(season), newestWeek(season)]);
  return resolveDisplayWeek(current, newest);
}

export const displayWeek = cache(async (season: number): Promise<number> => {
  return (
    (await cached(["displayWeek", season], () => displayWeekQuery(season), {
      tags: [`season:${season}`],
      revalidate: LINE_TTL,
    })) ?? displayWeekQuery(season)
  );
});

/** Scheduled games for the week — the full-slate size a sim must match. */
export const slateGameCount = cache(async (season: number, week: number): Promise<number> => {
  return (
    (await cached(["slateGameCount", season, week], () => slateGameCountQuery(season, week), {
      tags: [weekTag(season, week)],
      revalidate: RUN_TTL,
    })) ?? 0
  );
});

async function slateGameCountQuery(season: number, week: number): Promise<number> {
  const rows = await sql()`
    select count(*)::int as n from raw.schedules
    where season = ${season} and week = ${week} and game_type = 'REG'`;
  return rows[0]?.n ?? 0;
}

type CachedRunWithLineups = Omit<RunWithLineups, "created_at"> & { created_at: string };

/** Runs for a week plus lineup counts for one site+slate. */
export async function runsForWeekWithLineups(
  season: number,
  week: number,
  site: string,
  slateId: string,
): Promise<RunWithLineups[]> {
  const rows =
    (await cached(
      ["runsForWeekWithLineups", season, week, site, slateId],
      () => runsForWeekWithLineupsQuery(season, week, site, slateId),
      { tags: [weekTag(season, week)], revalidate: RUNS_LIST_TTL },
    )) ?? [];
  return rows.map((r) => ({
    ...r,
    created_at: new Date(r.created_at),
  }));
}

async function runsForWeekWithLineupsQuery(
  season: number,
  week: number,
  site: string,
  slateId: string,
): Promise<CachedRunWithLineups[]> {
  const rows = await sql()`
    select r.run_id, r.season, r.week, r.created_at, r.draws_per_game, r.git_sha,
           (select count(*)::int from model.proj_games p where p.run_id = r.run_id) as n_games,
           (select count(distinct game_id)::int from model.proj_players p
             where p.run_id = r.run_id and p.position not in ('DST', 'K', 'DL', 'LB', 'DB')) as n_player_games,
           exists (
             select 1 from model.proj_games p
             where p.run_id = r.run_id
               and (p.draws_path is null or btrim(p.draws_path) = '')
           ) as draws_pruned,
           (select count(*)::int from model.dfs_lineups l
             where l.run_id = r.run_id and l.site = ${site} and l.slate_id = ${slateId}) as n_lineups
    from model.sim_runs r
    where r.season = ${season} and r.week = ${week}
    order by created_at desc`;
  return rows.map((r) => {
    const parsed = RunRowSchema.parse(r);
    return {
      ...parsed,
      created_at: parsed.created_at.toISOString(),
      n_games: Number(r.n_games),
      n_player_games: Number(r.n_player_games),
      n_lineups: Number(r.n_lineups),
      draws_pruned: Boolean(r.draws_pruned),
    };
  });
}

export async function lineupRunForWeek(
  season: number,
  week: number,
  site: string,
  slateId: string,
  pinned?: string,
): Promise<{ run: RunWithLineups; buildInProgress: boolean } | null> {
  const [runs, slateGames] = await Promise.all([
    runsForWeekWithLineups(season, week, site, slateId),
    slateGameCount(season, week),
  ]);
  return pickLineupRun(runs, slateGames, pinned);
}

type CachedRunWithCount = Omit<RunWithCount, "created_at"> & { created_at: string };

/** Runs for a week, newest first (feeds the RunBadge's run picker). */
export const runsForWeek = cache(async (season: number, week: number): Promise<RunWithCount[]> => {
  const rows =
    (await cached(["runsForWeek", season, week], () => runsForWeekQuery(season, week), {
      tags: [weekTag(season, week)],
      revalidate: RUNS_LIST_TTL,
    })) ?? [];
  return rows.map((r) => ({
    ...r,
    created_at: new Date(r.created_at),
  }));
});

async function runsForWeekQuery(season: number, week: number): Promise<CachedRunWithCount[]> {
  const rows = await sql()`
    select r.run_id, r.season, r.week, r.created_at, r.draws_per_game, r.git_sha,
           (select count(*)::int from model.proj_games p where p.run_id = r.run_id) as n_games,
           (select count(distinct game_id)::int from model.proj_players p
             where p.run_id = r.run_id and p.position not in ('DST', 'K', 'DL', 'LB', 'DB')) as n_player_games,
           exists (
             select 1 from model.proj_games p
             where p.run_id = r.run_id
               and (p.draws_path is null or btrim(p.draws_path) = '')
           ) as draws_pruned
    from model.sim_runs r
    where r.season = ${season} and r.week = ${week}
    order by created_at desc`;
  return rows.map((r) => {
    const parsed = RunRowSchema.parse(r);
    return {
      ...parsed,
      created_at: parsed.created_at.toISOString(),
      n_games: Number(r.n_games),
      n_player_games: Number(r.n_player_games),
      draws_pruned: Boolean(r.draws_pruned),
    };
  });
}

/**
 * Newest run whose proj_games count equals the week's schedule. A pinned id wins when
 * present; a missing pin falls through to the full-slate rule. No complete run → null
 * so the schedule fallback can show.
 */
export function pickDefaultRun<
  T extends { run_id: string; created_at: Date; n_games: number; n_player_games: number },
>(
  runs: T[],
  slateGames: number,
  pinned?: string,
): T | null {
  if (runs.length === 0) return null;
  if (pinned) {
    const hit = runs.find((r) => r.run_id === pinned);
    if (hit) return hit;
  }
  const newest = (a: T, b: T) => b.created_at.getTime() - a.created_at.getTime();
  const full =
    slateGames > 0
      ? runs.filter((r) => r.n_games === slateGames && r.n_player_games === slateGames).sort(newest)
      : [];
  return full[0] ?? null;
}

/**
 * Lineups/Optimize: use the default run when it has lineups; otherwise the newest run
 * that has lineups for the slate. `buildInProgress` when the default run still has none.
 */
export function pickLineupRun<
  T extends { run_id: string; created_at: Date; n_games: number; n_player_games: number; n_lineups: number },
>(runs: T[], slateGames: number, pinned?: string): { run: T; buildInProgress: boolean } | null {
  const preferred = pickDefaultRun(runs, slateGames, pinned);
  if (!preferred) return null;
  if (preferred.n_lineups > 0) return { run: preferred, buildInProgress: false };
  const newest = (a: T, b: T) => b.created_at.getTime() - a.created_at.getTime();
  const withLineups = runs.filter((r) => r.n_lineups > 0).sort(newest);
  if (withLineups[0]) return { run: withLineups[0], buildInProgress: true };
  return { run: preferred, buildInProgress: false };
}

/** The run to display: pinned if present, else the newest full slate for the week. */
export async function runForWeek(season: number, week: number, runId?: string): Promise<RunWithCount | null> {
  const [runs, slateGames] = await Promise.all([runsForWeek(season, week), slateGameCount(season, week)]);
  return pickDefaultRun(runs, slateGames, runId);
}

export function newerRunExists(run: RunRow, runs: RunRow[]): boolean {
  return runs.some((r) => r.created_at > run.created_at);
}
