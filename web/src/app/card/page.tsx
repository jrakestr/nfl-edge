import Link from "next/link";
import { notFound } from "next/navigation";
import { CardLedger } from "@/components/coordination/CardLedger";
import { CardRecord } from "@/components/coordination/CardRecord";
import { FreshnessStrip, StaleBanner } from "@/components/coordination/FreshnessStrip";
import { workflowUnlocked } from "@/lib/actions/workflow";
import { weekDispatch } from "@/lib/card-dispatch";
import { CURRENT_SEASON } from "@/lib/config";
import { loadCard } from "@/lib/queries/card";
import { displayWeek } from "@/lib/queries/runs";

export const metadata = { title: "Card" };
export const dynamic = "force-dynamic";

export default async function Page({ searchParams }: PageProps<"/card">) {
  const sp = await searchParams;
  const season = CURRENT_SEASON;
  const week = sp.week == null ? await displayWeek(season) : Number(sp.week);
  if (!weekDispatch(week)) notFound();
  const [card, unlocked] = await Promise.all([loadCard(season, week), workflowUnlocked()]);
  const { items, snapshot, gate, upload, grades } = card;
  const canDecide = unlocked && Boolean(process.env.WORKFLOW_PASSWORD && process.env.GITHUB_DISPATCH_TOKEN);

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="t-title">Card</h1>
          <p className="mt-1 t-caption text-muted-foreground">
            {season} week {week}. Bets and lineups that cleared freshness and debate.
          </p>
        </div>
        <nav className="flex flex-wrap gap-4 t-caption underline" aria-label="Card links">
          <Link href={`/workflow?week=${week}`}>Workflow</Link>
          <Link href={`/audit?week=${week}`}>Audit</Link>
          <Link href={`/week/${week}`}>Edge board</Link>
        </nav>
      </header>
      <FreshnessStrip snapshot={snapshot} />
      <StaleBanner snapshot={snapshot} />
      {grades && <CardRecord grades={grades} />}
      {items == null ? (
        <p className="t-body text-warn" role="status">
          The card table is not in this database yet. Apply the coordination migration.
        </p>
      ) : (
        <CardLedger items={items} week={week} gate={gate} upload={upload} unlocked={canDecide} />
      )}
    </div>
  );
}
