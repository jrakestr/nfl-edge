import { EventTimeline } from "@/components/coordination/EventTimeline";
import { CURRENT_SEASON, DEFAULT_WEEK } from "@/lib/config";
import { auditEvents } from "@/lib/queries/coordination";
import { currentWeek } from "@/lib/queries/runs";

export const metadata = { title: "Audit" };
export const dynamic = "force-dynamic";

function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

export default async function Page({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const season = CURRENT_SEASON;
  const weekParam = Number(one(sp.week));
  const week =
    Number.isInteger(weekParam) && weekParam >= 1 ? weekParam : ((await currentWeek(season)) ?? DEFAULT_WEEK);
  const game = one(sp.game)?.trim() || null;
  const player = one(sp.player)?.trim() || null;
  const events = await auditEvents(season, week, game, player);

  return (
    <div className="flex flex-col gap-4">
      <header>
        <h1 className="t-title">Audit</h1>
        <p className="mt-1 t-caption text-muted-foreground">
          {season} week {week}
          {game ? ` · ${game}` : ""}. Each row is a conclusion that changed, with the reason first.
        </p>
      </header>
      <form className="flex flex-wrap items-end gap-3 t-body" method="get">
        <input type="hidden" name="week" value={week} />
        <label>Game ID<input name="game" defaultValue={game ?? ""} className="block rounded-md border p-2" /></label>
        <label>Player ID<input name="player" defaultValue={player ?? ""} className="block rounded-md border p-2" /></label>
        <button className="rounded-md bg-foreground px-4 py-2 text-background">Filter events</button>
      </form>
      {events == null ? (
        <p className="t-body text-warn" role="status">
          The event log is not in this database yet. Apply the coordination migration.
        </p>
      ) : (
        <EventTimeline events={events} />
      )}
    </div>
  );
}
