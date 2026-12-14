import { blockedInputs, cardUpload, type CardGate, type CardSalary } from "@/lib/card-safety";
import { sql } from "@/lib/db";
import { cardGrades, cardItems, freshnessSnapshot } from "./coordination";
import { slateId } from "./dfs";
import { pickDefaultRun, runsForWeekWithLineups } from "./runs";

async function weekGameCount(season: number, week: number): Promise<number> {
  const rows = await sql()`
    select count(*)::int as n from raw.schedules
    where season = ${season} and week = ${week} and coalesce(game_type, '') <> 'PRE'`;
  return rows[0]?.n ?? 0;
}

async function mainSalaries(season: number, week: number, slate: string): Promise<CardSalary[]> {
  const rows = await sql()`
    select d.player_dk_id, d.player_id, d.name, d.position, d.team, d.salary, d.game_info, o.status
    from raw.dk_salaries d
    left join raw.player_overrides o on o.player_id = d.player_id and o.season = ${season} and o.week = ${week}
    where d.site = 'dk' and d.slate_id = ${slate} and d.slate_type = 'classic'`;
  return rows.map((row) => ({
    dkId: String(row.player_dk_id), playerId: row.player_id, name: row.name,
    position: row.position, team: row.team, salary: row.salary, gameInfo: row.game_info, status: row.status,
  }));
}

/** Re-read everything on download; a link rendered before kickoff is not permission to export. */
export async function loadCard(season: number, week: number) {
  const slate = slateId(season, week, "main");
  const [items, snapshot, runs, games, grades] = await Promise.all([
    cardItems(season, week),
    freshnessSnapshot(season, week),
    runsForWeekWithLineups(season, week, "dk", slate),
    weekGameCount(season, week),
    cardGrades(season, week),
  ]);
  const run = pickDefaultRun(runs, games);
  const blocked = blockedInputs(snapshot);
  const hasPublished = items?.some((item) => item.kind === "lineup" && item.status === "published");
  const salaries = hasPublished && !blocked.length ? await mainSalaries(season, week, slate) : [];
  const gate: CardGate = { runId: run?.run_id ?? null, blocked, now: Date.now() };
  const upload = items && hasPublished && !blocked.length ? cardUpload(items, gate, salaries, slate) : null;
  return { items, snapshot, gate, upload, run, grades, slate };
}
