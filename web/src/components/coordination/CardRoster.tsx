import type { DfsSlot } from "@/lib/types";

export function CardRoster({
  players, salary, projection,
}: {
  players: DfsSlot[];
  salary: unknown;
  projection: unknown;
}) {
  return (
    <div className="flex flex-col gap-2">
      <p className="flex flex-wrap gap-x-4 t-body tnum">
        <span>Salary {typeof salary === "number" ? `$${salary.toLocaleString("en-US")}` : "—"}</span>
        <span>Projected {typeof projection === "number" ? projection.toFixed(1) : "—"} pts</span>
      </p>
      {players.length === 9 && players.every((p) => p.slot && p.name) ? (
        <ul className="grid gap-1 sm:grid-cols-2 xl:grid-cols-3">
          {players.map((player, i) => (
            <li key={i} className="flex items-center gap-2 rounded-md bg-muted px-2 py-1.5 t-body">
              <span className="w-12 shrink-0 t-colhead text-muted-foreground">{player.slot.replace(/\d+$/, "")}</span>
              <span className="font-semibold">{player.name}</span>
            </li>
          ))}
        </ul>
      ) : <p className="t-caption text-warn">Roster incomplete. Check the Main build.</p>}
    </div>
  );
}
