import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { WeekBoard } from "@/components/board/WeekBoard";
import { FreshnessStrip, StaleBanner } from "@/components/coordination/FreshnessStrip";
import { parseFilters } from "@/components/board/filters";
import type { RunOption } from "@/components/board/RunBadge";
import type { Density } from "@/components/board/PlainVerdictList";
import type { View } from "@/components/board/WeekHeader";
import { CURRENT_SEASON } from "@/lib/config";
import { boardRows, scheduleRows } from "@/lib/queries/board";
import { checksForRun } from "@/lib/queries/checks";
import { gameDetail } from "@/lib/queries/game-detail";
import { topPlayersByGame } from "@/lib/queries/players";
import { teamInputsForRun } from "@/lib/queries/team-inputs";
import { trackRecord, weekScoreboard } from "@/lib/queries/results";
import { newerRunExists, pickDefaultRun, runsForWeek, slateGameCount, weeksWithSchedule } from "@/lib/queries/runs";
import { freshnessSnapshot } from "@/lib/queries/coordination";
import { verdictsForRun } from "@/lib/queries/verdicts";
import type { GameChecks, RunRow } from "@/lib/types";

// Data changes only when `sim`/`lines` run; the page reads searchParams so it renders per
// request anyway. No caching layer: 16 rows a request against the session pooler is fine.
export const dynamic = "force-dynamic";

export async function generateMetadata({ params }: PageProps<"/week/[n]">): Promise<Metadata> {
  const { n } = await params;
  return { title: `Week ${n}` };
}

function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

function toOption(r: RunRow & { draws_pruned?: boolean }): RunOption {
  return {
    run_id: r.run_id,
    created_at: r.created_at.toISOString(),
    draws_per_game: r.draws_per_game,
    git_sha: r.git_sha,
    draws_pruned: r.draws_pruned,
  };
}

export default async function WeekPage({ params, searchParams }: PageProps<"/week/[n]">) {
  const { n } = await params;
  const sp = await searchParams;
  const week = Number(n);
  if (!Number.isInteger(week) || week < 1 || week > 22) notFound();

  const seasonParam = Number(one(sp.season));
  const season = Number.isInteger(seasonParam) && seasonParam > 2000 ? seasonParam : CURRENT_SEASON;
  const view: View = one(sp.view) === "table" ? "table" : "plain";
  const density: Density = one(sp.density) === "compact" ? "compact" : "full";
  const pinned = one(sp.run);
  const filters = parseFilters(sp);

  const openGameId = one(sp.game) ?? null;
  const emptyTrack = {
    gradedWeeks: 0,
    wins: 0,
    losses: 0,
    pushes: 0,
    roi: null,
    kellyRoi: null,
    sides: { wins: 0, losses: 0, pushes: 0 },
    totals: { wins: 0, losses: 0, pushes: 0 },
    moneyline: { wins: 0, losses: 0, pushes: 0 },
  };

  const [weeks, runs, slateGames, track, scoreboard] = await Promise.all([
    weeksWithSchedule(season),
    runsForWeek(season, week),
    slateGameCount(season, week),
    view === "table" ? trackRecord(season) : Promise.resolve(emptyTrack),
    weekScoreboard(season, week),
  ]);
  const run = pickDefaultRun(runs, slateGames, pinned);

  const [verdicts, rows, checks, playersByGame, teamInputs, openGameDetail] = run
    ? await Promise.all([
        verdictsForRun(run.run_id),
        boardRows(run.run_id),
        checksForRun(run.run_id),
        openGameId ? topPlayersByGame(run.run_id) : Promise.resolve({}),
        openGameId || view === "table" ? teamInputsForRun(run.run_id) : Promise.resolve({}),
        openGameId ? gameDetail(run.run_id, openGameId) : Promise.resolve(null),
      ])
    : [[], await scheduleRows(season, week), new Map<string, GameChecks>(), {}, {}, null];

  const snapshot = await freshnessSnapshot(season, week);

  return (
    <>
    <FreshnessStrip snapshot={snapshot} />
    <StaleBanner snapshot={snapshot} />
    <WeekBoard
      season={season}
      week={week}
      weeks={weeks}
      view={view}
      density={density}
      filters={filters}
      run={run ? toOption(run) : null}
      runs={runs.map(toOption)}
      stale={run ? newerRunExists(run, runs) : false}
      verdicts={verdicts}
      rows={rows}
      checks={Object.fromEntries(checks)}
      track={track}
      scoreboard={scoreboard}
      playersByGame={playersByGame}
      openGameId={openGameId}
      openGameDetail={openGameDetail}
      teamInputs={teamInputs}
    />
    </>
  );
}
