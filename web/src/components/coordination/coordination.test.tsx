import { render, screen } from "@testing-library/react";
import { CardLedger } from "./CardLedger";
import { CardRecord } from "./CardRecord";
import { DebateTranscript } from "./DebateTranscript";
import { EventTimeline } from "./EventTimeline";
import { StaleBanner } from "./FreshnessStrip";
import type { CardItem } from "@/lib/queries/coordination";

const bet: CardItem = {
  id: "c1",
  kind: "bet",
  status: "needs_human",
  slate: null,
  orchestrationId: "card",
  gameId: "2026_14_PHI_WAS",
  refKey: "bet:2026_14_PHI_WAS:spread:away",
  payload: { pick_label: "PHI +5.5", edge: 0.08, stake_kelly: 0.02, stake_flat: 1, kickoff: "2026-12-13T18:00:00Z" },
  basis: { debate_id: "debate-1", run_id: "run" },
  reason: "spread gap",
  confidence: 0.6,
  runId: "run",
  outcome: null,
  pnl: null,
  clvPoints: null,
  actualFpts: null,
  createdAt: "2026-12-13T18:00:00Z",
};

const gate = { runId: "run", now: Date.parse("2026-12-13T17:00:00Z"), blocked: [] };
const slots = ["QB", "RB", "RB2", "WR", "WR2", "WR3", "TE", "FLEX", "DST"];
const names = slots.map((slot) => `Player ${slot}`);

describe("coordination surfaces", () => {
  it("shows a stale banner that names the kind and keeps its space", () => {
    render(
      <StaleBanner
        snapshot={{
          missing: false,
          gameDay: true,
          rows: [{ kind: "odds", ageMin: 20, fetchedAt: null }],
        }}
      />,
    );
    const banner = screen.getByRole("status");
    expect(banner).toHaveTextContent("STALE — do not act");
    expect(banner).toHaveTextContent("odds");
    expect(banner.className).toMatch(/min-h-11/);
  });

  it("hides the banner when every kind is inside its limit", () => {
    const { container } = render(
      <StaleBanner
        snapshot={{
          missing: false,
          gameDay: false,
          rows: [{ kind: "odds", ageMin: 5, fetchedAt: null }],
        }}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("puts the withheld reason and the debate link on the card", () => {
    render(
      <CardLedger
        week={14}
        upload={null}
        gate={gate}
        unlocked={false}
        items={[
          bet,
          { ...bet, id: "c2", status: "withheld", reason: "Hurts OUT", basis: {} },
        ]}
      />,
    );
    expect(screen.getByText("PHI +5.5")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Debate transcript" })).toHaveAttribute("href", "/debate/debate-1");
    expect(screen.getByText(/Hurts OUT/)).toBeInTheDocument();
    expect(screen.getByText("Unlock workflow to decide")).toBeInTheDocument();
  });

  it("shows the complete roster, evidence, and decisions on both kinds without stakes on unresolved items", () => {
    const lineup: CardItem = {
      ...bet, id: "c2", kind: "lineup", slate: "main", refKey: "lineup:12",
      basis: { debate_id: "debate-2", evidence: { elo: [{ team: "PHI", rating: 1585 }] } },
      payload: { slots, names, kickoff: bet.payload.kickoff, salary_used: 49200, proj_fpts: 130 },
    };
    render(<CardLedger items={[bet, lineup]} week={14} upload={null} gate={gate} unlocked />);
    expect(screen.getAllByRole("button", { name: "Keep" })).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Drop" })).toHaveLength(2);
    expect(screen.getAllByRole("link", { name: "Debate transcript" })[1]).toHaveAttribute("href", "/debate/debate-2");
    expect(screen.getByText(/rating: 1,585/)).toBeInTheDocument();
    expect(screen.getAllByText(/^Player /)).toHaveLength(9);
    expect(screen.queryByText("2.00%")).not.toBeInTheDocument();
  });

  it("only shows a published stake before kickoff with fresh inputs", () => {
    const props = { week: 14, items: [{ ...bet, status: "published" }], upload: null, unlocked: true };
    const { rerender } = render(<CardLedger {...props} gate={gate} />);
    expect(screen.getByText("2.00%")).toBeInTheDocument();
    rerender(<CardLedger {...props} gate={{ ...gate, blocked: ["odds"] }} />);
    expect(screen.queryByText("2.00%")).not.toBeInTheDocument();
    rerender(<CardLedger {...props} gate={{ ...gate, now: Date.parse(String(bet.payload.kickoff)) }} />);
    expect(screen.queryByText("2.00%")).not.toBeInTheDocument();
  });

  it("renders the graded card record side by side with the raw sim baseline", () => {
    render(
      <CardRecord
        grades={{
          wins: 4, losses: 1, pushes: 0, flat_roi: 0.25, kelly_roi: 0.3,
          mean_clv: 0.85, lineup_actual_mean: 152.4,
          baseline_wins: 5, baseline_losses: 5, baseline_pushes: 1,
          baseline_flat_roi: -0.04, baseline_kelly_roi: -0.02,
          baseline_mean_clv: 0.1, baseline_lineup_actual_mean: 138.2,
        }}
      />,
    );
    expect(screen.getByText("Card (published)")).toBeInTheDocument();
    expect(screen.getByText("Raw sim baseline")).toBeInTheDocument();
    expect(screen.getByText("4-1")).toBeInTheDocument();
    expect(screen.getByText("5-5-1")).toBeInTheDocument();
    expect(screen.getByText("152.4")).toBeInTheDocument();
    expect(screen.getByText("138.2")).toBeInTheDocument();
  });

  it("leads an audit row with the reason, then before and after", () => {
    render(
      <EventTimeline
        events={[{
          id: 1,
          gameId: "2026_14_PHI_WAS",
          playerId: null,
          debateId: "11111111-1111-4111-8111-111111111111",
          sources: [{ kind: "odds", fetched_at: "2026-12-13T17:55:00Z" }],
          actor: "orchestrator",
          type: "conclusion_flipped",
          before: { status: "published", payload: { pick_label: "PHI +5.5" } },
          after: { status: "withheld", reason: "Hurts OUT" },
          reason: "Hurts OUT",
          createdAt: "2026-12-13T18:00:00Z",
        }]}
      />,
    );
    expect(screen.getByText("Hurts OUT")).toBeInTheDocument();
    expect(screen.getByText(/published · PHI \+5\.5/)).toBeInTheDocument();
    expect(screen.getByText(/withheld · Hurts OUT/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Debate transcript" })).toHaveAttribute(
      "href",
      "/debate/11111111-1111-4111-8111-111111111111",
    );
    expect(screen.getByText("Source data")).toBeInTheDocument();
  });

  it("marks debate rounds, basis evidence, and leaves a tie for a person", () => {
    render(
      <DebateTranscript
        verdict="needs_human · confidence within 0.1"
        messages={[{
          id: 1,
          agent: "betting",
          claimType: "opinion",
          content: "The gap is the prior, not a bet.",
          basis: [{ dataset_id: "sim:run-1", source_url: "db:model.sim_runs" }],
          confidence: 0.55,
          round: 1,
          createdAt: "2026-12-13T18:00:00Z",
        }]}
      />,
    );
    expect(screen.getByText("Round 1")).toBeInTheDocument();
    expect(screen.getByText(/opinion/)).toBeInTheDocument();
    expect(screen.getByText("Evidence (1)")).toBeInTheDocument();
    expect(screen.getByText(/sim:run-1/)).toBeInTheDocument();
    expect(screen.getByText(/needs_human/)).toBeInTheDocument();
  });
});
