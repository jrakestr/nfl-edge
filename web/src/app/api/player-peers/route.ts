import { NextResponse } from "next/server";
import { positionPeersForRun } from "@/lib/queries/players";
import { runForWeek } from "@/lib/queries/runs";

export const dynamic = "force-dynamic";

/** Same-position players from the week's run, for the start/sit compare picker. */
export async function GET(req: Request) {
  const url = new URL(req.url);
  const playerId = url.searchParams.get("player_id")?.trim() ?? "";
  const season = Number(url.searchParams.get("season"));
  const week = Number(url.searchParams.get("week"));
  if (!playerId || !Number.isInteger(season) || !Number.isInteger(week)) {
    return NextResponse.json({ error: "Need player_id, season, and week" }, { status: 400 });
  }
  const run = await runForWeek(season, week);
  const peers = run ? await positionPeersForRun(run.run_id, playerId, { season, week }) : [];
  return NextResponse.json({ peers });
}
