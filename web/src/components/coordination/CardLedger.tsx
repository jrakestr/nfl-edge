import Link from "next/link";
import { cardBlock, type CardGate, type CardUpload } from "@/lib/card-safety";
import { pct, price, signedPct } from "@/lib/edge";
import { shortStamp } from "@/lib/format";
import type { CardItem } from "@/lib/queries/coordination";
import { CardEvidence } from "./CardEvidence";
import { CardRoster } from "./CardRoster";
import { DecideRow } from "./DecideRow";

function number(value: unknown) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function matchup(gameId: string | null) {
  return gameId?.split("_").slice(-2).join(" @ ") ?? "—";
}

type ReviewProps = {
  item: CardItem;
  gate: CardGate;
  unlocked: boolean;
};

function Review({ item, gate, unlocked }: ReviewProps) {
  const debateId = item.basis.debate_id;
  const block = cardBlock(item, gate);
  const waiting = item.status === "needs_human";
  const kickoff = item.payload.kickoff;
  return (
    <div className="flex flex-col gap-2 t-caption">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-semibold">{waiting ? "Needs review" : item.status === "published" ? "Published" : "Withheld"}</span>
        {typeof kickoff === "string" && Number.isFinite(Date.parse(kickoff)) && (
          <span>Kickoff {shortStamp(kickoff)} ET</span>
        )}
        {item.status !== "withheld" && block && <span className="text-warn">{block}</span>}
        {typeof debateId === "string" && debateId && (
          <Link className="underline" href={`/debate/${encodeURIComponent(debateId)}`}>Debate transcript</Link>
        )}
        {waiting && !block && <DecideRow id={item.id} unlocked={unlocked} />}
      </div>
      {item.reason && <p>{item.reason}</p>}
      <CardEvidence item={item} />
    </div>
  );
}

function Lineup({ item, ...review }: ReviewProps) {
  const { names, slots, salary_used, proj_fpts } = item.payload;
  const players = Array.isArray(names) && Array.isArray(slots) && names.length === slots.length
    ? names.map((name, i) => ({
      name: typeof name === "string" ? name : "",
      slot: typeof slots[i] === "string" ? slots[i] : "",
    })) : [];
  return (
    <li className="flex flex-col gap-2 border-t py-3">
      <h3 className="t-body font-semibold">DK Main lineup {item.refKey.replace(/^lineup:/, "")}</h3>
      <CardRoster players={players} salary={salary_used} projection={proj_fpts} />
      {item.actualFpts != null && <p className="t-body tnum">Actual {item.actualFpts.toFixed(2)} pts</p>}
      <Review item={item} {...review} />
    </li>
  );
}

export function CardLedger({ items, week, gate, unlocked, upload }: {
  items: CardItem[];
  week: number;
  gate: CardGate;
  unlocked: boolean;
  upload: CardUpload | null;
}) {
  const shown = items.filter((item) => item.status === "published" || item.status === "needs_human");
  const bets = shown.filter((item) => item.kind === "bet");
  const lineups = shown.filter((item) => item.kind === "lineup");
  const withheld = items.filter((item) => item.status === "withheld");
  const graded = bets.filter((item) => item.status === "published" && item.outcome != null);
  const wins = graded.filter((item) => item.outcome === 1).length;

  return (
    <div className="flex flex-col gap-4">
      <section id="bets" className="card flex scroll-mt-20 flex-col gap-3 p-4" aria-label="Card bets">
        <h2 className="t-sentence font-semibold">Bets ({bets.length})</h2>
        {graded.length ? (
          <p className="t-caption text-muted-foreground tnum">
            Graded {wins}-{graded.length - wins}
          </p>
        ) : null}
        {bets.length === 0 ? (
          <p className="t-body text-muted-foreground">No published or waiting bets.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full t-body">
              <thead className="bg-muted">
                <tr>
                  {["Game and pick", "Price", "Edge", "¼ Kelly", "Flat", "Review"].map((label) => (
                    <th key={label} className="px-3 py-2 text-left t-colhead text-muted-foreground">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {bets.map((item) => {
                  const active = item.status === "published" && !cardBlock(item, gate);
                  return (
                    <tr key={item.id} className="h-12 border-t border-border-soft">
                      <td className="whitespace-nowrap px-3 py-3">
                        <p className="t-caption text-muted-foreground">{matchup(item.gameId)}</p>
                        <strong>{String(item.payload.pick_label ?? "—")}</strong>
                        {item.pnl != null && <p className="t-caption tnum">Net {item.pnl.toFixed(2)} units</p>}
                        {item.clvPoints != null && <p className="t-caption tnum">CLV {item.clvPoints.toFixed(2)}</p>}
                      </td>
                      <td className="px-3 tnum text-line">{price(number(item.payload.price))}</td>
                      <td className="px-3 tnum">{signedPct(number(item.payload.edge))}</td>
                      <td className="px-3 tnum">{active ? pct(number(item.payload.stake_kelly), 2) : "—"}</td>
                      <td className="px-3 tnum">{active ? number(item.payload.stake_flat) ?? "—" : "—"}</td>
                      <td className="min-w-56 px-3 py-3"><Review item={item} gate={gate} unlocked={unlocked} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section id="lineups" className="card flex scroll-mt-20 flex-col gap-2 p-4" aria-label="Card lineups">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="t-sentence font-semibold">Lineups ({lineups.length})</h2>
          {upload && ("csv" in upload ? (
            <a href={`/card/download?week=${week}&card=${upload.orchestrationId}`} download
              className="rounded-md bg-foreground px-4 py-3 t-body font-semibold text-background">
              Download published DK CSV
            </a>
          ) : <span className="t-caption text-warn">Download blocked: {upload.reason}</span>)}
        </div>
        {!lineups.length && <p className="t-body text-muted-foreground">No published or waiting lineups.</p>}
        <ul>
          {lineups.map((item) => <Lineup key={item.id} item={item} gate={gate} unlocked={unlocked} />)}
        </ul>
      </section>

      <details id="withheld" className="card scroll-mt-20 p-4">
        <summary className="t-body font-semibold">Withheld ({withheld.length})</summary>
        <ul className="mt-2 flex flex-col gap-1">
          {withheld.map((item) => item.kind === "lineup" ? (
            <Lineup key={item.id} item={item} gate={gate} unlocked={false} />
          ) : (
            <li key={item.id} className="border-t py-2 t-body">
              <strong>{matchup(item.gameId)}: {String(item.payload.pick_label ?? "—")}</strong>
              <Review item={item} gate={gate} unlocked={false} />
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}
