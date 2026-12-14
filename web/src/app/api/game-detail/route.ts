import { NextResponse } from "next/server";
import { boardRows, scheduleRows } from "@/lib/queries/board";
import { checksForRun } from "@/lib/queries/checks";
import { gameDetail } from "@/lib/queries/game-detail";
import { gameById, topPlayersByGame, type DrawerPlayer } from "@/lib/queries/players";
import { inputsForMatchup, teamInputsForRun, type TeamInput } from "@/lib/queries/team-inputs";
import { verdictsForRun } from "@/lib/queries/verdicts";
import type { BoardRow, GameChecks, GameDetail, VerdictPayload } from "@/lib/types";

export const dynamic = "force-dynamic";

export type GameDrawerData = {
  row: BoardRow | null;
  verdict: VerdictPayload | null;
  checks: GameChecks | null;
  players: DrawerPlayer[];
  detail: GameDetail | null;
  teamInputs: Record<string, TeamInput>;
};

/**
 * Drawer payload for one game, so opening a game on the board does not re-render the page.
 * `parts=detail` returns only the score grid, line history and correlations.
 */
export async function GET(req: Request) {
  const url = new URL(req.url);
  const gameId = url.searchParams.get("game_id")?.trim() ?? "";
  const runId = url.searchParams.get("run_id")?.trim() || null;
  const detailOnly = url.searchParams.get("parts") === "detail";
  if (!gameId) {
    return NextResponse.json({ error: "Need game_id" }, { status: 400 });
  }
  if (detailOnly) {
    const detail = runId ? await gameDetail(runId, gameId) : null;
    return NextResponse.json({ detail });
  }
  if (!runId) {
    const ctx = await gameById(gameId);
    if (!ctx) return NextResponse.json({ error: "Game not found" }, { status: 404 });
    const rows = await scheduleRows(ctx.season, ctx.week);
    const data: GameDrawerData = {
      row: rows.find((r) => r.game_id === gameId) ?? null,
      verdict: null,
      checks: null,
      players: [],
      detail: null,
      teamInputs: {},
    };
    return NextResponse.json(data);
  }
  const [rows, verdicts, checks, players, teamInputs, detail] = await Promise.all([
    boardRows(runId),
    verdictsForRun(runId),
    checksForRun(runId),
    topPlayersByGame(runId),
    teamInputsForRun(runId),
    gameDetail(runId, gameId),
  ]);
  const row = rows.find((r) => r.game_id === gameId) ?? null;
  const data: GameDrawerData = {
    row,
    verdict: verdicts.find((v) => v.game_id === gameId)?.payload ?? null,
    checks: checks.get(gameId) ?? null,
    players: players[gameId] ?? [],
    detail,
    teamInputs: row ? inputsForMatchup(teamInputs, row.away, row.home) : {},
  };
  return NextResponse.json(data);
}
