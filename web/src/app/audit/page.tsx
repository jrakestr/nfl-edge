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
  const events = await auditEvents(season, week, game);

  return (
    <div className="flex flex-col gap-4">
      <header>
        <h1 className="t-title">Audit</h1>
        <p className="mt-1 t-caption text-muted-foreground">
          {season} week {week}
          {game ? ` · ${game}` : ""}. Each row is a conclusion that changed, with the reason first.
        </p>
      </header>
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
