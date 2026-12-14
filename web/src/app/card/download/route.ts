import { cardIdDispatch, weekDispatch } from "@/lib/card-dispatch";
import { CURRENT_SEASON } from "@/lib/config";
import { uploadFilename } from "@/lib/dfs-upload";
import { loadCard } from "@/lib/queries/card";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const week = Number(params.get("week"));
  const id = cardIdDispatch(params.get("card"));
  const headers = { "Cache-Control": "private, no-store" };
  if (!weekDispatch(week) || !id) return new Response("Invalid card or week.", { status: 400, headers });
  const { upload, slate, gate } = await loadCard(CURRENT_SEASON, week);
  if (!upload || !("csv" in upload) || upload.orchestrationId !== id || !gate.runId) {
    return new Response("Download blocked. Refresh Card and check freshness, kickoff and roster status.", {
      status: 409, headers,
    });
  }
  return new Response(upload.csv, {
    headers: {
      ...headers,
      "Content-Type": "text/csv; charset=utf-8",
      "Content-Disposition": `attachment; filename="${uploadFilename(slate, gate.runId, "card")}"`,
    },
  });
}
