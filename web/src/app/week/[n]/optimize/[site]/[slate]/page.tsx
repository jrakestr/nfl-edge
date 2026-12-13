import type { Metadata } from "next";
import { EmptyState } from "@/components/EmptyState";
import { Optimizer } from "@/components/optimize/Optimizer";
import { SlateSelector } from "@/components/shell/SlateSelector";
import { CURRENT_SEASON } from "@/lib/config";
import { dfsLineups, dkPlayerNames, salaryLookup, salaryPositions, slateCorrelations, slateGameInfos, slateId, slatesForWeek } from "@/lib/queries/dfs";
import { blendPoints } from "@/lib/player-edit";
import { editsByPlayer, fpByPlayer, missByPlayer, ngsByPlayer, slatePlayers, sourceWeightsByPosition } from "@/lib/queries/players";
import { stripGames } from "@/lib/queries/strip-games";
import { slateCorrIds } from "@/lib/optimize/stack-suggestions";
import { lineupRunForWeek } from "@/lib/queries/runs";
import { filterGamesForSlate, missingSlateNotice, requestedSlate, resolveSlate } from "@/lib/slate";

export const dynamic = "force-dynamic";

export async function generateMetadata({
  params,
}: PageProps<"/week/[n]/optimize/[site]/[slate]">): Promise<Metadata> {
  const { n, site, slate } = await params;
  return { title: `Week ${n} · Optimize · ${site} · ${slate}` };
}

function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

export default async function Page({
  params,
  searchParams,
}: PageProps<"/week/[n]/optimize/[site]/[slate]">) {
  const { n, slate: pathSlate } = await params;
  const sp = await searchParams;
  const week = Number(n);
  const seasonParam = Number(one(sp.season));
  const season = Number.isInteger(seasonParam) && seasonParam > 2000 ? seasonParam : CURRENT_SEASON;
  const siteKey = "dk";
  const weekOk = Number.isInteger(week) && week >= 1 && week <= 22;
  const weekSide = weekOk
    ? Promise.all([
        stripGames(season, week),
        dkPlayerNames(siteKey, season, week),
        missByPlayer(season, week),
        editsByPlayer(season, week),
        sourceWeightsByPosition(season, week),
      ])
    : Promise.resolve([
        [],
        [] as string[],
        {} as Record<string, number>,
        {} as Record<string, number>,
        {} as Awaited<ReturnType<typeof sourceWeightsByPosition>>,
      ] as [
        Awaited<ReturnType<typeof stripGames>>,
        string[],
        Record<string, number>,
        Record<string, number>,
        Awaited<ReturnType<typeof sourceWeightsByPosition>>,
      ]);
  weekSide.catch(() => {});
  const available = weekOk ? await slatesForWeek(season, week, siteKey) : [];
  const requested = requestedSlate(pathSlate, one(sp.slate));
  const resolved = resolveSlate(requested, available);
  if (resolved.missing) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="t-title">Optimize</h1>
        {available.length ? (
          <SlateSelector week={n} site={siteKey} page="optimize" slate={available[0]!} slates={available} />
        ) : null}
        <EmptyState title={`${requested || "Slate"} has no salaries`}>
          {missingSlateNotice(season, weekOk ? week : 1, requested || "main")}
        </EmptyState>
      </div>
    );
  }
  const slate = resolved.slate;
  const sid = weekOk ? slateId(season, week, slate) : "";
  const picked = weekOk ? await lineupRunForWeek(season, week, siteKey, sid, one(sp.run)) : null;
  const run = picked?.run ?? null;

  const playersPromise = run ? slatePlayers(run.run_id, siteKey, sid, { season, week }) : Promise.resolve([]);
  const dependents = playersPromise.then((ps) => {
    const ids = ps.map((p) => p.player_id);
    const empty: Record<string, number> = {};
    return Promise.all([
      weekOk && ids.length ? ngsByPlayer(season, week, ids) : Promise.resolve(empty),
      weekOk && ids.length ? fpByPlayer(season, week, ids) : Promise.resolve(empty),
      run ? slateCorrelations(run.run_id, slateCorrIds(ps)) : Promise.resolve([] as Awaited<ReturnType<typeof slateCorrelations>>),
    ] as const);
  });
  const [players, [ngs, fp, pairs], simLineups, lookup, infos, [chips, salaryNames, miss, edits, posWeights]] =
    await Promise.all([
      playersPromise,
      dependents,
      run ? dfsLineups(run.run_id, siteKey, sid) : Promise.resolve([]),
      run ? salaryLookup(siteKey, sid) : Promise.resolve({} as Awaited<ReturnType<typeof salaryLookup>>),
      sid ? slateGameInfos(siteKey, sid) : Promise.resolve([] as string[]),
      weekSide,
    ]);
  const merged = players.map((p) => {
    const ngsVal = ngs[p.player_id] ?? null;
    const fpVal = fp[p.player_id] ?? null;
    const w = p.position ? (posWeights[p.position] ?? null) : null;
    return {
      ...p,
      ngs_fpts: ngsVal,
      fp_fpts: fpVal,
      blend_fpts: blendPoints(p.fpts_dk_mean, fpVal, ngsVal, w),
      mean_miss: miss[p.player_id] ?? null,
      point_delta: edits[p.player_id] ?? 0,
    };
  });
  const teams = Object.fromEntries(Object.entries(lookup).map(([k, v]) => [k, v.team]));
  const strip = infos.length ? filterGamesForSlate(chips, infos) : chips;

  return (
    <Optimizer
      week={n}
      site={siteKey}
      slate={slate}
      slates={available}
      slateId={sid}
      runId={run?.run_id ?? null}
      players={merged}
      pairs={pairs}
      simLineups={simLineups}
      teams={teams}
      positions={salaryPositions(lookup)}
      salaryNames={salaryNames}
      fallbackFrom={players.length === 0 ? slate : null}
      buildInProgress={picked?.buildInProgress ?? false}
      strip={strip}
    />
  );
}
