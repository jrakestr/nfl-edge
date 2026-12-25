import { cache } from "react";
import { cached, LINE_TTL, RUN_TTL, runTag, weekTag } from "@/lib/cache";
import { sql } from "@/lib/db";
import { kickoffLabel } from "@/lib/format";
import { kickoffWindow } from "@/lib/kickoff";
import { elevatedByInjury } from "@/lib/queries/elevated";
import { WeekPlayerSchema, type GameContext, type PlayerHeader, type WeekPlayer } from "@/lib/types";

/** Player header from the crosswalk; null when the id does not resolve. */
export const playerById = cache(playerByIdQuery);

async function playerByIdQuery(gsisId: string): Promise<PlayerHeader | null> {
  const rows = await sql()`
    select gsis_id, display_name, position, latest_team
    from raw.players where gsis_id = ${gsisId} limit 1`;
  return (rows[0] as PlayerHeader | undefined) ?? null;
}

export const gameById = cache(gameByIdQuery);

async function gameByIdQuery(gameId: string): Promise<GameContext | null> {
  const rows = await sql()`
    select game_id, season, week, home_team as home, away_team as away,
           to_char(gameday, 'YYYY-MM-DD') as gameday, gametime
    from raw.schedules where game_id = ${gameId} limit 1`;
  return (rows[0] as GameContext | undefined) ?? null;
}

export async function weekPlayers(runId: string): Promise<WeekPlayer[]> {
  // Typical game = prior-season per-game DK (scoring.yaml + bonuses). Fallback: DK AvgPointsPerGame.
  const rows = await sql()`
    with run as (
      select season, week, created_at from model.sim_runs where run_id = ${runId}::uuid
    ),
    hist as (
      select w.player_id, avg(
        coalesce((w.stats->>'passing_yards')::float, 0) * 0.04
        + coalesce((w.stats->>'passing_tds')::float, 0) * 4
        + coalesce(
            (w.stats->>'interceptions')::float,
            (w.stats->>'passing_interceptions')::float,
            0
          ) * -1
        + coalesce((w.stats->>'rushing_yards')::float, 0) * 0.1
        + coalesce((w.stats->>'rushing_tds')::float, 0) * 6
        + coalesce((w.stats->>'receptions')::float, 0) * 1
        + coalesce((w.stats->>'receiving_yards')::float, 0) * 0.1
        + coalesce((w.stats->>'receiving_tds')::float, 0) * 6
        + (
            coalesce((w.stats->>'rushing_fumbles_lost')::float, 0)
            + coalesce((w.stats->>'receiving_fumbles_lost')::float, 0)
            + coalesce((w.stats->>'sack_fumbles_lost')::float, 0)
          ) * -1
        + (
            coalesce((w.stats->>'passing_2pt_conversions')::float, 0)
            + coalesce((w.stats->>'rushing_2pt_conversions')::float, 0)
            + coalesce((w.stats->>'receiving_2pt_conversions')::float, 0)
          ) * 2
        + case when coalesce((w.stats->>'passing_yards')::float, 0) >= 300 then 3 else 0 end
        + case when coalesce((w.stats->>'rushing_yards')::float, 0) >= 100 then 3 else 0 end
        + case when coalesce((w.stats->>'receiving_yards')::float, 0) >= 100 then 3 else 0 end
      ) as typical_dk
      from raw.player_stats_weekly w
      cross join run
      where w.season = run.season - 1
      group by w.player_id
    ),
    dk as (
      select distinct on (s.player_id) s.player_id, s.avg_points
      from raw.dk_salaries s
      cross join run
      where s.site = 'dk'
        and s.player_id is not null
        and split_part(s.slate_id, '_', 1)::int = run.season
        and split_part(s.slate_id, '_', 2)::int = run.week
      order by s.player_id,
               case when split_part(s.slate_id, '_', 3) = 'main' then 0 else 1 end
    )
    select pp.player_id,
           coalesce(p.display_name, pp.player_id) as display_name,
           pp.position, pp.team, pp.game_id,
           pp.fpts_dk_mean::float8 as fpts_dk_mean,
           coalesce(hist.typical_dk, dk.avg_points)::float8 as typical_dk,
           pp.stat_summary -> 'fpts_ppr' -> 'hist' as hist,
           o.status as override_status,
           o.updated_at as override_updated_at,
           run.created_at as run_created_at
    from model.proj_players pp
    cross join run
    left join raw.players p on p.gsis_id = pp.player_id
    left join hist on hist.player_id = pp.player_id
    left join dk on dk.player_id = pp.player_id
    left join raw.player_overrides o
      on o.player_id = pp.player_id and o.season = run.season and o.week = run.week
    where pp.run_id = ${runId}::uuid and coalesce(pp.position, '') not in ('DST', 'DL', 'LB', 'DB')
    order by pp.fpts_dk_mean desc nulls last, coalesce(p.display_name, pp.player_id)`;
  return rows.map((r) => {
    const hist = r.hist && typeof r.hist === "object" ? r.hist : null;
    return WeekPlayerSchema.parse({ ...r, hist });
  });
}

function isoStamp(v: unknown): string | null {
  if (v == null) return null;
  if (v instanceof Date) return v.toISOString();
  return String(v);
}

type FreshOverride = { status: string | null; updated_at: string | null };

/** Injury status for the week. Not cached: a promote or a new report shows on the next load. */
async function freshOverrides(season: number, week: number): Promise<Record<string, FreshOverride>> {
  const rows = await sql()`
    select player_id, status, updated_at
    from raw.player_overrides
    where season = ${season} and week = ${week}`;
  const out: Record<string, FreshOverride> = {};
  for (const r of rows) {
    out[String(r.player_id)] = {
      status: r.status != null ? String(r.status) : null,
      updated_at: isoStamp(r.updated_at),
    };
  }
  return out;
}

function applyInjuryFlags(
  players: WeekPlayer[],
  elevated: Map<string, { reason: string; depthAsOf: string | null }>,
  overrides: Record<string, FreshOverride>,
): WeekPlayer[] {
  return players.map((p) => {
    const elev = elevated.get(p.player_id);
    const ov = overrides[p.player_id];
    return {
      ...p,
      elevated: Boolean(elev),
      elevated_reason: elev?.reason ?? null,
      depth_as_of: elev?.depthAsOf ?? null,
      override_status: ov?.status ?? null,
      override_updated_at: ov?.updated_at ?? null,
    };
  });
}

export type SlateLineInfo = {
  market_spread: number | null;
  market_total: number | null;
  market_line_is_fair: boolean;
};

/**
 * Latest spread & total per game for `(season, week)`, coalescing `model.market_lines_frozen_at_kickoff`
 * over `raw.schedules`, then `model.proj_games` fair lines as fallback. Cached at `LINE_TTL` (60s)
 * so moving pre-kickoff lines are never trapped inside `RUN_TTL`.
 */
export async function latestSlateLines(
  runId: string,
  season: number,
  week: number,
): Promise<Record<string, SlateLineInfo>> {
  const rows = await cached(
    ["latestSlateLines", runId, season, week],
    () => latestSlateLinesQuery(runId, season, week),
    { tags: [weekTag(season, week), runTag(runId)], revalidate: LINE_TTL },
  );
  return rows ?? {};
}

async function latestSlateLinesQuery(
  runId: string,
  season: number,
  week: number,
): Promise<Record<string, SlateLineInfo>> {
  const rows = await sql()`
    with latest as (
      select game_id, spread_line, total_line
      from model.market_lines_frozen_at_kickoff
      where game_id = any(array(
        select game_id from raw.schedules
        where season = ${season} and week = ${week} and game_type = 'REG'
      ))
    )
    select s.game_id,
           coalesce(m.spread_line, s.spread_line, pg.fair_spread)::float8 as market_spread,
           coalesce(m.total_line, s.total_line, pg.fair_total)::float8 as market_total,
           (
             (m.spread_line is null and s.spread_line is null and pg.fair_spread is not null)
             or (m.total_line is null and s.total_line is null and pg.fair_total is not null)
           ) as market_line_is_fair
    from raw.schedules s
    left join latest m on m.game_id = s.game_id
    left join model.proj_games pg on pg.run_id = ${runId}::uuid and pg.game_id = s.game_id
    where s.season = ${season} and s.week = ${week} and s.game_type = 'REG'`;
  const out: Record<string, SlateLineInfo> = {};
  for (const r of rows) {
    if (!r.game_id) continue;
    out[String(r.game_id)] = {
      market_spread: r.market_spread != null ? Number(r.market_spread) : null,
      market_total: r.market_total != null ? Number(r.market_total) : null,
      market_line_is_fair: Boolean(r.market_line_is_fair),
    };
  }
  return out;
}

export function applySlateLines(
  players: WeekPlayer[],
  lines: Record<string, SlateLineInfo>,
): WeekPlayer[] {
  return players.map((p) => {
    const info = p.game_id ? lines[p.game_id] : undefined;
    if (!info) return p;
    return {
      ...p,
      market_spread: info.market_spread ?? p.market_spread ?? null,
      market_total: info.market_total ?? p.market_total ?? null,
      market_line_is_fair: info.market_line_is_fair,
    };
  });
}

/** One row per DK id on this slate. Unprojected salary rows still appear. */
export async function slatePlayers(
  runId: string,
  site: string,
  slateId: string,
  asOf?: { season: number; week: number },
): Promise<WeekPlayer[]> {
  const meta = asOf
    ? asOf
    : await sql()`select season, week from model.sim_runs where run_id = ${runId}::uuid`.then((m) => ({
        season: Number(m[0]?.season ?? 0),
        week: Number(m[0]?.week ?? 0),
      }));
  const [players, elevated, overrides, lines] = await Promise.all([
    cachedSlatePlayers(runId, site, slateId, meta),
    meta.season && meta.week ? elevatedByInjury(meta.season, meta.week) : Promise.resolve(new Map()),
    meta.season && meta.week ? freshOverrides(meta.season, meta.week) : Promise.resolve({}),
    meta.season && meta.week ? latestSlateLines(runId, meta.season, meta.week) : Promise.resolve({}),
  ]);
  return applySlateLines(applyInjuryFlags(players, elevated, overrides), lines);
}

async function cachedSlatePlayers(
  runId: string,
  site: string,
  slateId: string,
  meta: { season: number; week: number },
): Promise<WeekPlayer[]> {
  const rows = await cached(
    ["slatePlayers", runId, site, slateId, meta.season, meta.week],
    () => slatePlayersQuery(runId, site, slateId, meta),
    { tags: [runTag(runId)], revalidate: RUN_TTL },
  );
  return rows ?? [];
}

async function slatePlayersQuery(
  runId: string,
  site: string,
  slateId: string,
  meta: { season: number; week: number },
): Promise<WeekPlayer[] | null> {
  const rowsPromise = sql()`
    with run as (
      select season, week, created_at from model.sim_runs where run_id = ${runId}::uuid
    ),
    sal as (
      select distinct on (s.player_dk_id)
        s.player_dk_id, s.player_id, s.name, s.position, s.team, s.salary, s.avg_points, s.game_info
      from raw.dk_salaries s
      where s.site = ${site} and s.slate_id = ${slateId}
      order by s.player_dk_id, case when s.roster_position = 'FLEX' then 1 else 0 end
    ),
    mapped as (
      select s.player_dk_id,
             coalesce(s.player_id, x.gsis_id) as player_id,
             s.name, s.position, s.salary, s.avg_points, s.game_info,
             case upper(coalesce(s.team, ''))
               when 'LAR' then 'LA'
               when 'JAC' then 'JAX'
               when 'WSH' then 'WAS'
               else s.team
             end as nfl_team
      from sal s
      left join raw.dk_player_crosswalk x on x.player_dk_id = s.player_dk_id
    )
    select coalesce(mapped.player_id, mapped.player_dk_id) as player_id,
           mapped.player_dk_id,
           coalesce(p.display_name, mapped.name) as display_name,
           coalesce(pp.position, mapped.position) as position,
           coalesce(pp.team, mapped.nfl_team) as team,
           coalesce(pp.game_id, sch.game_id) as game_id,
           case
             when coalesce(pp.team, mapped.nfl_team) = sch.home_team then sch.away_team
             when coalesce(pp.team, mapped.nfl_team) = sch.away_team then sch.home_team
             else null
           end as opponent,
           to_char(sch.gameday, 'YYYY-MM-DD') as gameday,
           sch.gametime,
           sch.location,
           sch.roof,
           sch.home_team,
           sch.spread_line::float8 as market_spread,
           sch.total_line::float8 as market_total,
           mapped.salary,
           pp.fpts_dk_mean::float8 as fpts_dk_mean,
           pp.fpts_dk_sd::float8 as fpts_dk_sd,
           (pp.stat_summary -> 'fpts_ppr' ->> 'p10')::float8 as floor,
           (pp.stat_summary -> 'fpts_ppr' ->> 'p25')::float8 as p25,
           (pp.stat_summary -> 'fpts_ppr' ->> 'p90')::float8 as ceiling,
           e.own_field_proj::float8 as proj_own,
           e.own_field_sim::float8 as sim_own,
           mapped.avg_points::float8 as typical_dk,
           ov.status as override_status,
           ov.updated_at as override_updated_at,
           run.created_at as run_created_at
    from mapped
    cross join run
    left join model.proj_players pp
      on pp.run_id = ${runId}::uuid and pp.player_id = mapped.player_id
    left join raw.players p on p.gsis_id = mapped.player_id
    left join model.dfs_exposure e
      on e.run_id = ${runId}::uuid and e.site = ${site}
      and e.slate_id = ${slateId} and e.player_id = mapped.player_id
    left join raw.player_overrides ov
      on ov.season = run.season and ov.week = run.week and ov.player_id = mapped.player_id
    left join raw.schedules sch
      on sch.season = run.season and sch.week = run.week
      and (
        sch.home_team = coalesce(pp.team, mapped.nfl_team)
        or sch.away_team = coalesce(pp.team, mapped.nfl_team)
      )
    order by pp.fpts_dk_mean desc nulls last, coalesce(p.display_name, mapped.name)`;
  const oppPromise =
    meta.season && meta.week
      ? oppPlusMinusByTeamPos(meta.season, meta.week)
      : Promise.resolve(new Map<string, number>());
  const [rows, oppPlusMinus] = await Promise.all([rowsPromise, oppPromise]);
  if (rows.length === 0) return null;
  return rows.map((r) => {
    const salary = r.salary != null ? Number(r.salary) : null;
    const fpts = r.fpts_dk_mean != null ? Number(r.fpts_dk_mean) : null;
    const gameday = r.gameday != null ? String(r.gameday) : null;
    const gametime = r.gametime != null ? String(r.gametime) : null;
    const location = r.location != null ? String(r.location) : null;
    const nflTeam = r.team != null ? String(r.team) : null;
    const homeTeam = r.home_team != null ? String(r.home_team) : null;
    const homeAway = nflTeam && homeTeam ? (nflTeam === homeTeam ? "home" : "away") : null;
    const opp = r.opponent != null ? String(r.opponent) : null;
    const pos = r.position != null ? String(r.position) : null;
    const oppPm = opp && pos ? (oppPlusMinus.get(`${opp}:${pos}`) ?? null) : null;
    return WeekPlayerSchema.parse({
      ...r,
      hist: null,
      override_updated_at: isoStamp(r.override_updated_at),
      run_created_at: isoStamp(r.run_created_at),
      elevated: false,
      elevated_reason: null,
      depth_as_of: null,
      salary,
      value: salary != null && salary > 0 && fpts != null ? fpts / (salary / 1000) : null,
      kickoff: gameday ? kickoffLabel(gameday, gametime) : null,
      gameday,
      gametime,
      location,
      roof: r.roof != null ? String(r.roof) : null,
      home_away: homeAway,
      market_total: r.market_total != null ? Number(r.market_total) : null,
      market_spread: r.market_spread != null ? Number(r.market_spread) : null,
      opp_plus_minus: oppPm,
      kickoff_window: gameday ? kickoffWindow(gameday, gametime, location) : null,
    });
  });
}

/**
 * Positional defensive DK points allowed minus league average for each `${oppTeam}:${position}`
 * strictly before `week` in `season` (as-of rule). Empty map when usage rows are absent.
 */
export async function oppPlusMinusByTeamPos(
  season: number,
  week: number,
): Promise<Map<string, number>> {
  if (week <= 1) return new Map();
  const hit = await cached(["oppPlusMinus", season, week], () => oppPlusMinusQuery(season, week), {
    tags: [weekTag(season, week)],
    revalidate: RUN_TTL,
  });
  return hit ? new Map(Object.entries(hit)) : new Map();
}

async function oppPlusMinusQuery(
  season: number,
  week: number,
): Promise<Record<string, number> | null> {
  try {
    const rows = await sql()`
      with team_pos_game as (
        select s.opponent_team as def_team, s.position, s.week,
               sum(coalesce((s.stats ->> 'fantasy_points_ppr')::float8, 0))::float8 as pts_allowed
        from raw.player_stats_weekly s
        where s.season = ${season} and s.week < ${week} and s.week <= 18
          and s.opponent_team is not null
          and s.position in ('QB', 'RB', 'WR', 'TE')
          and s.stats ->> 'season_type' = 'REG'
        group by s.opponent_team, s.position, s.week
      ),
      def_avg as (
        select def_team, position, avg(pts_allowed)::float8 as avg_allowed
        from team_pos_game
        group by def_team, position
      ),
      league_avg as (
        select position, avg(avg_allowed)::float8 as lg_allowed
        from def_avg
        group by position
      )
      select d.def_team, d.position, (d.avg_allowed - l.lg_allowed)::float8 as opp_pm
      from def_avg d
      join league_avg l on l.position = d.position`;
    const out: Record<string, number> = {};
    for (const r of rows) {
      if (r.def_team && r.position && r.opp_pm != null) {
        out[`${String(r.def_team)}:${String(r.position)}`] = Number(r.opp_pm);
      }
    }
    return out;
  } catch {
    return null;
  }
}

export type DrawerPlayer = {
  player_id: string;
  display_name: string;
  position: string | null;
  fpts_dk_mean: number | null;
};

export type PeerOption = {
  player_id: string;
  display_name: string;
  team: string | null;
  position: string | null;
  fpts_dk_mean: number | null;
  /** FantasyPros DK points for this week. Null when that pull has no row. */
  fp_fpts: number | null;
};

/** Every other player on the current run, for head-to-head compare. */
export async function positionPeersForRun(
  runId: string,
  excludePlayerId: string,
  asOf?: { season: number; week: number },
): Promise<PeerOption[]> {
  const metaPromise = asOf
    ? Promise.resolve(asOf)
    : sql()`select season, week from model.sim_runs where run_id = ${runId}::uuid`.then((m) => ({
        season: Number(m[0]?.season ?? 0),
        week: Number(m[0]?.week ?? 0),
      }));
  const [rows, { season, week }] = await Promise.all([
    sql()`
    select pp.player_id,
           coalesce(p.display_name, pp.player_id) as display_name,
           pp.team,
           pp.position,
           pp.fpts_dk_mean::float8 as fpts_dk_mean
    from model.proj_players pp
    left join raw.players p on p.gsis_id = pp.player_id
    where pp.run_id = ${runId}::uuid
      and pp.player_id <> ${excludePlayerId}
    order by pp.fpts_dk_mean desc nulls last, coalesce(p.display_name, pp.player_id)`,
    metaPromise,
  ]);
  const ids = rows.map((r) => String(r.player_id));
  const fp = season && week ? await fpByPlayer(season, week, ids) : {};
  return rows.map((r) => {
    const id = String(r.player_id);
    return {
      player_id: id,
      display_name: String(r.display_name),
      team: r.team != null ? String(r.team) : null,
      position: r.position != null ? String(r.position) : null,
      fpts_dk_mean: r.fpts_dk_mean != null ? Number(r.fpts_dk_mean) : null,
      fp_fpts: fp[id] ?? null,
    };
  });
}

/** Top 10 DK projections per game for the edge-board drawer. */
export async function topPlayersByGame(runId: string): Promise<Record<string, DrawerPlayer[]>> {
  return (
    (await cached(["topPlayersByGame", runId], () => topPlayersByGameQuery(runId), {
      tags: [runTag(runId)],
      revalidate: RUN_TTL,
    })) ?? {}
  );
}

async function topPlayersByGameQuery(runId: string): Promise<Record<string, DrawerPlayer[]>> {
  const rows = await sql()`
    with ranked as (
      select pp.game_id, pp.player_id, pp.position, pp.fpts_dk_mean,
             row_number() over (partition by pp.game_id order by pp.fpts_dk_mean desc nulls last) as rn
      from model.proj_players pp
      where pp.run_id = ${runId}::uuid and coalesce(pp.position, '') not in ('DL', 'LB', 'DB')
    )
    select r.game_id,
           r.player_id,
           coalesce(p.display_name, r.player_id) as display_name,
           r.position,
           r.fpts_dk_mean::float8 as fpts_dk_mean
    from ranked r
    left join raw.players p on p.gsis_id = r.player_id
    where r.rn <= 10
    order by r.game_id, r.rn`;
  const out: Record<string, DrawerPlayer[]> = {};
  for (const r of rows) {
    const gid = String(r.game_id);
    const list = out[gid] ?? (out[gid] = []);
    list.push({
      player_id: String(r.player_id),
      display_name: String(r.display_name),
      position: r.position != null ? String(r.position) : null,
      fpts_dk_mean: r.fpts_dk_mean != null ? Number(r.fpts_dk_mean) : null,
    });
  }
  return out;
}

/** DK ids whose override is out/doubtful and was set after the displayed run. */
export async function staleDkIds(season: number, week: number, runCreatedAt: Date): Promise<Set<string>> {
  const rows = await sql()`
    select distinct s.player_dk_id
    from raw.dk_salaries s
    join raw.player_overrides o on o.player_id = s.player_id
    where o.season = ${season} and o.week = ${week}
      and lower(o.status) in ('out', 'doubtful')
      and o.updated_at > ${runCreatedAt}
      and s.player_dk_id is not null`;
  return new Set(rows.map((r) => String(r.player_dk_id)));
}

/** Current week overrides for the pick-one screens. */
export async function weekOverrides(
  season: number,
  week: number,
): Promise<Record<string, { status: string | null; usage: number | null }>> {
  const rows = await sql()`
    select player_id, status, usage_multiplier::float8 as usage
    from raw.player_overrides
    where season = ${season} and week = ${week} and player_id is not null`;
  const out: Record<string, { status: string | null; usage: number | null }> = {};
  for (const r of rows) {
    out[String(r.player_id)] = {
      status: r.status != null ? String(r.status) : null,
      usage: r.usage != null ? Number(r.usage) : null,
    };
  }
  return out;
}

/** RTS fpts_dk per player_id; empty if the file was never loaded. Benchmark only. */
export async function rtsByPlayer(
  season: number,
  week: number,
): Promise<Record<string, number>> {
  try {
    const rows = await sql()`
      select player_id, fpts_dk::float8 as rts_fpts
      from raw.external_players
      where source = 'rts' and season = ${season} and week = ${week}
        and player_id is not null and fpts_dk is not null`;
    const out: Record<string, number> = {};
    for (const r of rows) {
      if (r.player_id == null || r.rts_fpts == null) continue;
      out[String(r.player_id)] = Number(r.rts_fpts);
    }
    return out;
  } catch {
    return {};
  }
}

/**
 * His average miss before this week: actual DraftKings points minus the sim.
 * One row per player. Empty when the table is missing. Earlier weeks only.
 */
export async function missByPlayer(season: number, week: number): Promise<Record<string, number>> {
  return (
    (await cached(["missByPlayer", season, week], () => missByPlayerQuery(season, week), {
      tags: [weekTag(season, week)],
      revalidate: RUN_TTL,
    })) ?? {}
  );
}

async function missByPlayerQuery(season: number, week: number): Promise<Record<string, number>> {
  try {
    const rows = await sql()`
      select player_id, avg(residual_dk)::float8 as mean_miss
      from (
        select distinct on (player_id, week) player_id, residual_dk
        from model.player_proj_actual
        where season = ${season} and week < ${week}
          and had_opportunity
          and residual_dk is not null
        order by player_id, week, graded_at desc nulls last
      ) one
      group by player_id`;
    const out: Record<string, number> = {};
    for (const r of rows) {
      if (r.player_id == null || r.mean_miss == null) continue;
      out[String(r.player_id)] = Number(r.mean_miss);
    }
    return out;
  } catch {
    return {};
  }
}

/** Saved plus/minus steps for this week. Empty when the table is not there yet. */
export async function editsByPlayer(season: number, week: number): Promise<Record<string, number>> {
  try {
    const rows = await sql()`
      select player_id, delta
      from model.player_point_edits
      where season = ${season} and week = ${week}`;
    const out: Record<string, number> = {};
    for (const r of rows) {
      if (r.player_id == null || r.delta == null) continue;
      out[String(r.player_id)] = Number(r.delta);
    }
    return out;
  } catch {
    return {};
  }
}

/** NFLGameSim fpts_dk per player_id; empty if the table is missing. Benchmark only. */
export async function ngsByPlayer(
  season: number,
  week: number,
  playerIds: string[],
): Promise<Record<string, number>> {
  if (playerIds.length === 0) return {};
  try {
    const rows = await sql()`
      select player_id, fpts_dk::float8 as ngs_fpts
      from raw.external_players
      where source = 'nflgamesim' and season = ${season} and week = ${week}
        and player_id = any(${playerIds})`;
    const out: Record<string, number> = {};
    for (const r of rows) {
      if (r.player_id == null || r.ngs_fpts == null) continue;
      out[String(r.player_id)] = Number(r.ngs_fpts);
    }
    return out;
  } catch {
    return {};
  }
}

/** FantasyPros fpts_dk per player_id (latest pull); empty if nothing was pulled. Benchmark only. */
export async function fpByPlayer(
  season: number,
  week: number,
  playerIds: string[],
): Promise<Record<string, number>> {
  if (playerIds.length === 0) return {};
  try {
    const rows = await sql()`
      select player_id, fpts_dk::float8 as fp_fpts
      from raw.external_players
      where source = 'fantasypros' and season = ${season} and week = ${week}
        and player_id = any(${playerIds})`;
    const out: Record<string, number> = {};
    for (const r of rows) {
      if (r.player_id == null || r.fp_fpts == null) continue;
      out[String(r.player_id)] = Number(r.fp_fpts);
    }
    return out;
  } catch {
    return {};
  }
}

export type PlayerActual = { fpts_dk: number; had_opportunity: boolean };

/**
 * Realized DK points per player_id for a week, from model.player_fpts_actual. `graded` is false
 * until the week has any actuals, so an ungraded week shows an em dash and not DNP.
 */
export async function actualsByPlayer(
  season: number,
  week: number,
): Promise<{ graded: boolean; byPlayer: Record<string, PlayerActual> }> {
  const rows = await sql()`
    select player_id, fpts_dk::float8 as fpts_dk, had_opportunity
    from model.player_fpts_actual
    where season = ${season} and week = ${week} and season_type = 'REG'`;
  const byPlayer: Record<string, PlayerActual> = {};
  for (const r of rows) {
    byPlayer[String(r.player_id)] = {
      fpts_dk: Number(r.fpts_dk),
      had_opportunity: Boolean(r.had_opportunity),
    };
  }
  return { graded: rows.length > 0, byPlayer };
}

/**
 * Inverse-MAE^2 source weights per position strictly before `week` in `season` (as-of rule).
 * Used to compute the adaptive `blend_fpts` column on the Players and Optimizer tables.
 */
export async function sourceWeightsByPosition(
  season: number,
  week: number,
): Promise<Record<string, { ours: number; fp: number; ngs: number }>> {
  return (
    (await cached(["sourceWeightsByPosition", season, week], () => sourceWeightsQuery(season, week), {
      tags: [weekTag(season, week)],
      revalidate: RUN_TTL,
    })) ?? {}
  );
}

async function sourceWeightsQuery(
  season: number,
  week: number,
): Promise<Record<string, { ours: number; fp: number; ngs: number }>> {
  if (week <= 1) return {};
  try {
    const rows = await sql()`
      select pa.position,
             avg(abs(pa.proj_dk_mean - pa.actual_dk))::float8 as mae_ours,
             count(*) filter (where fp.fpts_dk is not null)::int as n_fp,
             avg(abs(fp.fpts_dk - pa.actual_dk)) filter (where fp.fpts_dk is not null)::float8 as mae_fp,
             count(*) filter (where ngs.fpts_dk is not null)::int as n_ngs,
             avg(abs(ngs.fpts_dk - pa.actual_dk)) filter (where ngs.fpts_dk is not null)::float8 as mae_ngs
      from model.player_proj_actual pa
      left join raw.external_players fp
        on fp.source = 'fantasypros' and fp.season = pa.season
        and fp.week = pa.week and fp.player_id = pa.player_id
      left join raw.external_players ngs
        on ngs.source = 'nflgamesim' and ngs.season = pa.season
        and ngs.week = pa.week and ngs.player_id = pa.player_id
      where pa.season = ${season} and pa.week < ${week}
        and pa.had_opportunity and pa.actual_dk is not null and pa.proj_dk_mean is not null
      group by pa.position`;
    const out: Record<string, { ours: number; fp: number; ngs: number }> = {};
    for (const r of rows) {
      if (!r.position || r.mae_ours == null) continue;
      const invOurs = 1 / Math.max(Number(r.mae_ours), 0.5) ** 2;
      const invFp = Number(r.n_fp ?? 0) >= 10 && r.mae_fp != null ? 1 / Math.max(Number(r.mae_fp), 0.5) ** 2 : 0;
      const invNgs = Number(r.n_ngs ?? 0) >= 10 && r.mae_ngs != null ? 1 / Math.max(Number(r.mae_ngs), 0.5) ** 2 : 0;
      const sum = invOurs + invFp + invNgs;
      if (sum > 0) {
        out[String(r.position)] = {
          ours: invOurs / sum,
          fp: invFp / sum,
          ngs: invNgs / sum,
        };
      }
    }
    return out;
  } catch {
    return {};
  }
}
