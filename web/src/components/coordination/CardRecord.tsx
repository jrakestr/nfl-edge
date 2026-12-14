import { signedPct } from "@/lib/edge";
import type { GradeSummary } from "@/lib/queries/coordination";

function record(wins: number | null | undefined, losses: number | null | undefined, pushes: number | null | undefined) {
  if (wins == null || losses == null) return "—";
  return pushes ? `${wins}-${losses}-${pushes}` : `${wins}-${losses}`;
}

function num(value: number | null | undefined, digits = 2): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(digits) : "—";
}

export function CardRecord({ grades }: { grades: GradeSummary }) {
  const rows = [
    {
      label: "Card (published)",
      wlp: record(grades.wins, grades.losses, grades.pushes),
      flat: signedPct(grades.flat_roi, 1),
      kelly: signedPct(grades.kelly_roi, 1),
      clv: num(grades.mean_clv, 2),
      lineups: num(grades.lineup_actual_mean, 1),
    },
    {
      label: "Raw sim baseline",
      wlp: record(grades.baseline_wins, grades.baseline_losses, grades.baseline_pushes),
      flat: signedPct(grades.baseline_flat_roi, 1),
      kelly: signedPct(grades.baseline_kelly_roi, 1),
      clv: num(grades.baseline_mean_clv, 2),
      lineups: num(grades.baseline_lineup_actual_mean, 1),
    },
  ];
  return (
    <section className="card overflow-x-auto p-4" aria-label="Graded record">
      <h2 className="t-sentence font-semibold">Graded record</h2>
      <table className="mt-2 w-full whitespace-nowrap text-right t-body tnum">
        <thead className="bg-muted t-colhead text-muted-foreground">
          <tr>
            <th className="px-3 py-2 text-left">Selection</th>
            <th className="px-3 py-2">W-L</th>
            <th className="px-3 py-2">Flat ROI</th>
            <th className="px-3 py-2">¼ Kelly ROI</th>
            <th className="px-3 py-2">Mean CLV</th>
            <th className="px-3 py-2">Lineup pts</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.label} className="h-12 border-t border-border-soft">
              <td className="px-3 text-left font-semibold">{row.label}</td>
              <td className="px-3">{row.wlp}</td>
              <td className="px-3">{row.flat}</td>
              <td className="px-3">{row.kelly}</td>
              <td className="px-3">{row.clv}</td>
              <td className="px-3">{row.lineups}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
