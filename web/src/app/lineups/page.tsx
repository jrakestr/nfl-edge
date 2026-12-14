import { LineupReview } from "@/components/dfs/LineupReview";
import { CURRENT_SEASON } from "@/lib/config";
import { dfsExposure, dfsLineupsWithSettings, dkPlayerNames, salaryLookup, salaryPositions, slateId, slatesForWeek, stackCorrelations } from "@/lib/queries/dfs";
import { staleDkIds } from "@/lib/queries/players";
import { displayWeek, lineupRunForWeek } from "@/lib/queries/runs";

export const dynamic = "force-dynamic";
export const metadata = { title: "Lineups" };

export default async function Page() {
  const week = await displayWeek(CURRENT_SEASON);
  const sid = slateId(CURRENT_SEASON, week, "main");
  const salaryNames = dkPlayerNames("dk", CURRENT_SEASON, week);
  const [slates, picked] = await Promise.all([
    slatesForWeek(CURRENT_SEASON, week, "dk"),
    lineupRunForWeek(CURRENT_SEASON, week, "dk", sid),
  ]);
  const run = picked?.run ?? null;
  const [built, exposure, lookup, correlations, stale] = run
    ? await Promise.all([
        dfsLineupsWithSettings(run.run_id, "dk", sid),
        dfsExposure(run.run_id, "dk", sid),
        salaryLookup("dk", sid),
        stackCorrelations(run.run_id, "dk", sid),
        staleDkIds(CURRENT_SEASON, week, run.created_at),
      ])
    : [{ lineups: [], settings: null }, [], {}, [], new Set<string>()];
  const teams = Object.fromEntries(Object.entries(lookup).map(([k, v]) => [k, v.team]));
  return (
    <LineupReview
      week={String(week)}
      site="dk"
      slate="main"
      runId={run?.run_id ?? null}
      slateId={sid}
      lineups={built.lineups}
      exposure={exposure}
      teams={teams}
      positions={salaryPositions(lookup)}
      correlations={correlations}
      staleDkIds={stale}
      buildInProgress={picked?.buildInProgress ?? false}
      slates={slates}
      settings={built.settings}
      salaryNames={await salaryNames}
    />
  );
}
