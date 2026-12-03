import type { Metadata } from "next";
import { PropDetail } from "@/components/prop/PropDetail";
import { CURRENT_SEASON } from "@/lib/config";
import { gameById, playerById } from "@/lib/queries/players";
import {
  matchupRows,
  playerCorrs,
  playerFairProps,
  playerFptsActual,
  playerLog,
  playerNews,
  playerWeekGames,
  playerWeekLog,
  propHistogram,
  propTimeline,
} from "@/lib/queries/props";
import { displayWeek, runForWeek } from "@/lib/queries/runs";
import { defenseVsPosition, playerUsage } from "@/lib/queries/usage";
import type { Hist } from "@/lib/types";

export const dynamic = "force-dynamic";

export async function generateMetadata({
  params,
}: PageProps<"/players/[game]/[player]">): Promise<Metadata> {
  const { player } = await params;
  const header = await playerById(player);
  return { title: header?.display_name ?? "Player" };
}

export default async function PlayerDetailPage({ params }: PageProps<"/players/[game]/[player]">) {
  const { game, player } = await params;
  const [header, ctx, openWeek] = await Promise.all([
    playerById(player),
    gameById(game),
    displayWeek(CURRENT_SEASON),
  ]);
  const season = ctx?.season ?? CURRENT_SEASON;
  const week = ctx?.week ?? openWeek;
  const opp = ctx && header?.latest_team ? (header.latest_team === ctx.home ? ctx.away : ctx.home) : null;
  const runPromise = runForWeek(season, week);
  const fairsPromise = runPromise.then((ready) => (ready ? playerFairProps(ready.run_id, player) : []));
  const gatedPromise = Promise.all([runPromise, fairsPromise]).then(([ready, fairs]) => {
    if (fairs.length === 0) return null;
    return Promise.all([
      playerLog(player, 20),
      ready ? playerCorrs(ready.run_id, player) : Promise.resolve([]),
      matchupRows(header?.latest_team ?? null, opp, season, week),
      ctx ? propTimeline(ctx.season, ctx.week, player, fairs[0]!.stat) : Promise.resolve([]),
    ]);
  });
  const [run, weekLog, actualRows, games, fairs, news, usage, defense, fptsHist, gated] = await Promise.all([
    runPromise,
    playerWeekLog(player, season, week),
    playerFptsActual(player),
    playerWeekGames(player, season, header?.latest_team ?? null),
    fairsPromise,
    playerNews(player),
    playerUsage(player, season, week),
    defenseVsPosition(season, week, opp, header?.position ?? null),
    runPromise.then((ready) => (ready ? propHistogram(ready.run_id, player, "fpts_ppr") : null)),
    gatedPromise,
  ]);
  const histByStat: Record<string, Hist | null> = {};
  const [log, corrs, matchup, timeline] = gated ?? [[], [], [], []];
  for (const fair of gated ? fairs : []) {
    histByStat[fair.stat] = fair.hist ?? null;
  }
  return (
    <PropDetail
      player={header}
      game={ctx}
      playerId={player}
      fairs={fairs}
      log={log}
      corrs={corrs}
      matchup={matchup}
      timeline={timeline}
      histByStat={histByStat}
      actualRows={actualRows}
      currentSeason={CURRENT_SEASON}
      drawsPruned={Boolean(run?.draws_pruned)}
      asOf={{ season, week }}
      seasonLog={weekLog.log}
      projections={weekLog.projections}
      simProjections={weekLog.simProjections}
      games={games}
      usage={usage}
      defense={defense}
      fptsHist={fptsHist}
      opponent={opp}
      news={news}
      compareEnabled={Boolean(run)}
      basePath="/players"
    />
  );
}
