import { render, screen } from "@testing-library/react";
import { CardLedger } from "./CardLedger";
import { DebateTranscript } from "./DebateTranscript";
import { EventTimeline } from "./EventTimeline";
import { StaleBanner } from "./FreshnessStrip";
import type { CardItem } from "@/lib/queries/coordination";

const bet: CardItem = {
  id: "c1",
  kind: "bet",
  status: "needs_human",
  gameId: "2026_14_PHI_WAS",
  refKey: "bet:2026_14_PHI_WAS:spread:away",
  payload: { pick_label: "PHI +5.5", edge: 0.08, stake_kelly: 0.02, stake_flat: 1 },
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
        unlocked={false}
        items={[
          bet,
          { ...bet, id: "c2", status: "withheld", reason: "Hurts OUT", basis: {} },
        ]}
      />,
    );
    expect(screen.getByText("PHI +5.5")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Debate" })).toHaveAttribute("href", "/debate/debate-1");
    expect(screen.getByText(/Hurts OUT/)).toBeInTheDocument();
    expect(screen.getByText("Unlock workflow to decide")).toBeInTheDocument();
  });

  it("leads an audit row with the reason, then before and after", () => {
    render(
      <EventTimeline
        events={[{
          id: 1,
          gameId: "2026_14_PHI_WAS",
          playerId: null,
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
  });

  it("marks debate rounds and leaves a tie for a person", () => {
    render(
      <DebateTranscript
        verdict="No transcript. An unresolved item stays needs_human."
        messages={[{
          id: 1,
          agent: "betting",
          claimType: "opinion",
          content: "The gap is the prior, not a bet.",
          basis: [],
          confidence: 0.55,
          round: 1,
          createdAt: "2026-12-13T18:00:00Z",
        }]}
      />,
    );
    expect(screen.getByText("Round 1")).toBeInTheDocument();
    expect(screen.getByText(/opinion/)).toBeInTheDocument();
    expect(screen.getByText(/needs_human/)).toBeInTheDocument();
  });
});
