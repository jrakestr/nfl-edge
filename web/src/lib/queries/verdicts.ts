import { cached, LINE_TTL, runTag } from "@/lib/cache";
import { sql } from "@/lib/db";
import { VerdictRowSchema, type VerdictRow } from "@/lib/types";

/**
 * One verdict per game for a run, at each game's newest market snapshot
 * (`model.verdicts_latest`, migration 0005). Sorted by kickoff asc (then game_id);
 * `fail` rows sink to the bottom regardless of kickoff.
 *
 * Same join as the `verdicts_latest` view, with the newest-line lookup limited to the run's games
 * so Postgres does not rank every historical game's lines.
 */
export async function verdictsForRun(runId: string): Promise<VerdictRow[]> {
  return (
    (await cached(["verdictsForRun", runId], () => verdictsQuery(runId), {
      tags: [runTag(runId)],
      revalidate: LINE_TTL,
    })) ?? []
  );
}

async function verdictsQuery(runId: string): Promise<VerdictRow[]> {
  const rows = await sql()`
    select v.game_id, v.market_line_id::int as market_line_id, v.payload
    from model.verdicts v
    join (
      select id from model.market_lines_frozen_at_kickoff
      where game_id = any(array(select game_id from model.proj_games where run_id = ${runId}::uuid))
    ) m on m.id = v.market_line_id
    where v.run_id = ${runId}::uuid`;
  return sortVerdicts(rows.map((r) => VerdictRowSchema.parse(r)));
}

export function verdictKickoffKey(v: VerdictRow): string {
  const ko = v.payload.kickoff?.trim() ?? "";
  const withTime = ko.includes(" ") ? ko : `${ko} 99:99`;
  return `${withTime} ${v.game_id}`;
}

export function sortVerdicts(rows: VerdictRow[]): VerdictRow[] {
  return [...rows].sort((a, b) => {
    const fa = a.payload.status === "fail" ? 1 : 0;
    const fb = b.payload.status === "fail" ? 1 : 0;
    if (fa !== fb) return fa - fb;
    return verdictKickoffKey(a).localeCompare(verdictKickoffKey(b));
  });
}
