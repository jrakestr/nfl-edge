import type { Metadata } from "next";
import { EmptyState } from "@/components/EmptyState";
import { GamesList } from "@/components/games/GamesList";
import { SlateSelector } from "@/components/shell/SlateSelector";
import { CURRENT_SEASON } from "@/lib/config";
import { boardRows, scheduleRows } from "@/lib/queries/board";
import { checksForRun } from "@/lib/queries/checks";
import { slateGameInfos, slateId, slatesForWeek } from "@/lib/queries/dfs";
import { gameDetail } from "@/lib/queries/game-detail";
import { ngsByGame, trenchRanksForWeek } from "@/lib/queries/games";
import { topPlayersByGame } from "@/lib/queries/players";
import { teamInputsForRun } from "@/lib/queries/team-inputs";
import { weekScoreboard } from "@/lib/queries/results";
import { pickDefaultRun, runsForWeek, slateGameCount } from "@/lib/queries/runs";
import { noProjectionsNotice } from "@/lib/format";
import { requestedSlate, resolveSlate, filterGamesForSlate, missingSlateNotice } from "@/lib/slate";
import { verdictsForRun } from "@/lib/queries/verdicts";

export const dynamic = "force-dynamic";

export async function generateMetadata({ params }: PageProps<"/week/[n]/games">): Promise<Metadata> {
  const { n } = await params;
  return { title: `Week ${n} · Games` };
}

function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

export default async function Page({
  params,
  searchParams,
}: PageProps<"/week/[n]/games">) {
  const { n } = await params;
  const sp = await searchParams;
  const week = Number(n);
  const seasonParam = Number(one(sp.season));
  const season = Number.isInteger(seasonParam) && seasonParam > 2000 ? seasonParam : CURRENT_SEASON;
  const weekOk = Number.isInteger(week) && week >= 1 && week <= 22;
  const pinned = one(sp.run);
  const [runs, weekGames, available] = weekOk
    ? await Promise.all([
        runsForWeek(season, week),
        slateGameCount(season, week),
        slatesForWeek(season, week, "dk"),
      ])
    : [[], 0, [] as string[]];
  const requested = requestedSlate(undefined, one(sp.slate));
  const resolved = resolveSlate(requested, available);
  if (resolved.missing) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="t-title">Games</h1>
        {available.length ? (
          <SlateSelector week={week} site="dk" page="games" slate={available[0]!} slates={available} />
        ) : null}
        <EmptyState title={`${requested || "Slate"} has no salaries`}>
          {missingSlateNotice(season, weekOk ? week : 1, requested || "main")}
        </EmptyState>
      </div>
    );
  }
  const slate = resolved.slate;
  const run = pickDefaultRun(runs, weekGames, pinned);
  const sid = weekOk ? slateId(season, week, slate) : "";
  const openGameId = one(sp.game) ?? null;
  const runRowsPromise = run ? boardRows(run.run_id) : null;
  const ngsPromise: Promise<Awaited<ReturnType<typeof ngsByGame>>> = runRowsPromise
    ? runRowsPromise.then((rs) => ngsByGame(rs.map((r) => r.game_id)))
    : Promise.resolve({});

  const [allRows, verdicts, checks, playersByGame, infos, scoreboard, teamInputs, trenchRanks, openGameDetail] = run && runRowsPromise
    ? await Promise.all([
        runRowsPromise,
        verdictsForRun(run.run_id),
        checksForRun(run.run_id),
        topPlayersByGame(run.run_id),
        sid ? slateGameInfos("dk", sid) : Promise.resolve([] as string[]),
        weekScoreboard(season, week),
        teamInputsForRun(run.run_id),
        weekOk ? trenchRanksForWeek(season, week) : Promise.resolve({}),
        openGameId ? gameDetail(run.run_id, openGameId) : Promise.resolve(null),
      ])
    : await Promise.all([
        scheduleRows(season, week),
        Promise.resolve([]),
        Promise.resolve(new Map()),
        Promise.resolve({}),
        sid ? slateGameInfos("dk", sid) : Promise.resolve([] as string[]),
        weekScoreboard(season, week),
        Promise.resolve({}),
        weekOk ? trenchRanksForWeek(season, week) : Promise.resolve({}),
        Promise.resolve(null),
      ]);

  const slateRows = infos.length ? filterGamesForSlate(allRows, infos) : allRows;
  const onSlate = new Set(slateRows.map((r) => r.game_id));
  const startedOffSlate = allRows.filter((r) => r.has_started && !onSlate.has(r.game_id));
  const filtered = [...slateRows, ...startedOffSlate];
  const ngs = await ngsPromise;
  const rows = filtered.map((r) => ({ ...r, ...ngs[r.game_id] }));

  return (
    <GamesList
      week={weekOk ? week : undefined}
      rows={rows}
      weekTotal={weekGames || allRows.length}
      slateCount={slateRows.length}
      verdicts={Object.fromEntries(verdicts.map((v) => [v.game_id, v.payload]))}
      checks={Object.fromEntries(checks)}
      playersByGame={playersByGame}
      openGameId={openGameId}
      openGameDetail={openGameDetail}
      scoreboard={scoreboard}
      fallbackFrom={slateRows.length === 0 ? slate : null}
      notice={run ? null : weekOk ? noProjectionsNotice(week) : null}
      runCreatedAt={run ? run.created_at.toISOString() : null}
      runId={run?.run_id ?? null}
      teamInputs={teamInputs}
      trenchRanks={trenchRanks}
      toolbar={
        <SlateSelector key="slate" week={week} site="dk" page="games" slate={slate} slates={available} />
      }
    />
  );
}
