import { CardLedger } from "@/components/coordination/CardLedger";
import { FreshnessStrip, StaleBanner } from "@/components/coordination/FreshnessStrip";
import { workflowUnlocked } from "@/lib/actions/workflow";
import { CURRENT_SEASON, DEFAULT_WEEK } from "@/lib/config";
import { cardItems, freshnessSnapshot } from "@/lib/queries/coordination";
import { currentWeek } from "@/lib/queries/runs";

export const metadata = { title: "Card" };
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
  const [snapshot, items, unlocked] = await Promise.all([
    freshnessSnapshot(season, week),
    cardItems(season, week),
    workflowUnlocked(),
  ]);

  return (
    <div className="flex flex-col gap-4">
      <header>
        <h1 className="t-title">Card</h1>
        <p className="mt-1 t-caption text-muted-foreground">
          {season} week {week}. Bets and lineups that cleared freshness and debate.
        </p>
      </header>
      <FreshnessStrip snapshot={snapshot} />
      <StaleBanner snapshot={snapshot} />
      {items == null ? (
        <p className="t-body text-warn" role="status">
          The card table is not in this database yet. Apply the coordination migration.
        </p>
      ) : (
        <CardLedger items={items} unlocked={unlocked} />
      )}
    </div>
  );
}
