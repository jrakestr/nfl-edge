import Link from "next/link";
import type { CardItem } from "@/lib/queries/coordination";
import { DecideRow } from "./DecideRow";

function num(value: unknown): string {
  if (typeof value !== "number" || Number.isNaN(value)) return "—";
  return value.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

function text(value: unknown): string {
  if (value == null || value === "") return "—";
  return String(value);
}

export function CardLedger({
  items,
  unlocked,
}: {
  items: CardItem[];
  unlocked: boolean;
}) {
  const bets = items.filter((item) => item.kind === "bet" && item.status !== "withheld");
  const lineups = items.filter((item) => item.kind === "lineup" && item.status === "published");
  const withheld = items.filter((item) => item.status === "withheld");
  const graded = bets.filter((item) => item.outcome != null);
  const wins = graded.filter((item) => item.outcome === 1).length;

  return (
    <div className="flex flex-col gap-6">
      <section className="card flex flex-col gap-3 p-4" aria-label="Card bets">
        <h2 className="t-sentence font-semibold">Bets</h2>
        {graded.length ? (
          <p className="t-caption text-muted-foreground tnum">
            Graded {wins}-{graded.length - wins}. Flat results sit on each row.
          </p>
        ) : null}
        {bets.length === 0 ? (
          <p className="t-body text-muted-foreground">No published or waiting bets.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full t-body">
              <thead className="bg-muted">
                <tr>
                  {["Pick", "Edge", "Kelly", "Flat", "Status", ""].map((label) => (
                    <th key={label} className="px-3 py-2 text-left t-colhead text-muted-foreground">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {bets.map((item) => {
                  const debateId = typeof item.basis.debate_id === "string" ? item.basis.debate_id : null;
                  return (
                    <tr key={item.id} className="h-12 border-t border-border-soft">
                      <td className="px-3 font-semibold">{text(item.payload.pick_label)}</td>
                      <td className="px-3 tnum">{num(item.payload.edge)}</td>
                      <td className="px-3 tnum">{num(item.payload.stake_kelly)}</td>
                      <td className="px-3 tnum">{num(item.payload.stake_flat)}</td>
                      <td className="px-3">{item.status === "needs_human" ? "Needs a person" : "Published"}</td>
                      <td className="px-3">
                        <span className="flex flex-wrap items-center gap-2">
                          {debateId ? (
                            <Link className="underline" href={`/debate/${debateId}`}>
                              Debate
                            </Link>
                          ) : null}
                          {item.status === "needs_human" ? (
                            <DecideRow id={item.id} unlocked={unlocked} />
                          ) : null}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card flex flex-col gap-2 p-4" aria-label="Card lineups">
        <h2 className="t-sentence font-semibold">Lineups</h2>
        <p className="t-caption text-muted-foreground tnum">{lineups.length} published</p>
        <ul className="flex flex-col gap-2">
          {lineups.map((item) => (
            <li key={item.id} className="t-body">
              <span className="font-semibold">{item.refKey}</span>
              <span className="text-muted-foreground"> · salary {num(item.payload.salary_used)}</span>
              <span className="text-muted-foreground"> · proj {num(item.payload.proj_fpts)}</span>
            </li>
          ))}
        </ul>
      </section>

      <details className="card p-4">
        <summary className="t-body font-semibold">Withheld ({withheld.length})</summary>
        <ul className="mt-2 flex flex-col gap-1">
          {withheld.map((item) => (
            <li key={item.id} className="t-caption">
              <span className="font-semibold">{item.refKey}</span>
              <span className="text-muted-foreground"> — {item.reason ?? "withheld"}</span>
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}
