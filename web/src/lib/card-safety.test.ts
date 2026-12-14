import { blockedInputs, cardUpload, type CardSalary } from "./card-safety";
import type { CardItem } from "./queries/coordination";

const gate = { runId: "sim", now: Date.parse("2026-12-13T17:00:00Z"), blocked: [] };
const slate = "2026_14_main";
const slots = ["QB", "RB", "RB2", "WR", "WR2", "WR3", "TE", "FLEX", "DST"];
const salaries: CardSalary[] = slots.map((slot, i) => ({
  dkId: String(i + 1), playerId: `p${i}`, name: `Player ${i}`, salary: 5000, status: null,
  position: slot === "FLEX" ? "WR" : slot.replace(/\d$/, ""),
  gameInfo: `${i === 8 ? "SEA@LA" : "CHI@MIA"} 12/13/2026 01:00PM ET`, team: i === 8 ? "SEA" : "CHI",
}));
const item: CardItem = {
  id: "c1", kind: "lineup", slate, status: "published", runId: "sim", orchestrationId: "agent",
  refKey: "lineup:1", gameId: null, basis: {}, reason: null, confidence: null,
  actualFpts: null, clvPoints: null, outcome: null, pnl: null, createdAt: new Date(gate.now).toISOString(),
  payload: { dk_ids: salaries.map((p) => p.dkId), names: salaries.map((p) => p.name), slots,
    salary_used: 45000, proj_fpts: 145.2, kickoff: "2026-12-13T18:00:00Z" },
};

describe("card publication gates", () => {
  it("requires every gated source, even when the view is partial", () => {
    const rows = ["odds", "injuries", "depth_chart"].map((kind) => ({
      kind, ageMin: 10, fetchedAt: "2026-12-13T16:50:00Z",
    }));
    const snapshot = { gameDay: true, missing: false, rows };
    expect(blockedInputs(snapshot)).toEqual([]);
    expect(blockedInputs({ ...snapshot, rows: rows.slice(1) })).toEqual(["odds"]);
    expect(blockedInputs({ ...snapshot, missing: true })).toEqual(["freshness view"]);
    rows[0].ageMin = 10.01;
    expect(blockedInputs(snapshot)).toEqual(["odds"]);
  });

  it("uploads only published rows in DK order, never pending, withheld or superseded rows", () => {
    const others = ["needs_human", "withheld", "superseded", "draft"].map((status) => ({ ...item, status }));
    expect(cardUpload(others, gate, salaries, slate)).toHaveProperty("reason");
    expect(cardUpload([item], gate, salaries, "2026_15_main")).toHaveProperty("reason");
    expect(cardUpload([item, ...others], gate, salaries, slate)).toEqual({
      orchestrationId: "agent", csv: "QB,RB,RB,WR,WR,WR,TE,FLEX,DST\r\n1,2,3,4,5,6,7,8,9\r\n",
    });
  });

  it("fails closed at kickoff, on stale data, with an old sim, or with any invalid row", () => {
    for (const changed of [{ blocked: ["injuries"] }, { runId: "new" }, { now: gate.now + 3600000 }]) {
      expect(cardUpload([item], { ...gate, ...changed }, salaries, slate)).toHaveProperty("reason");
    }
    for (const invalid of [
      { kickoff: null }, { salary_used: 45001 }, { salary_used: 55000 }, { dk_ids: [] },
      { slots: slots.toReversed() }, { names: [] }, { dk_ids: salaries.map(() => "1") },
    ]) {
      expect(cardUpload([item, { ...item, payload: { ...item.payload, ...invalid } }], gate, salaries, slate)).toHaveProperty("reason");
    }
    for (const rows of [
      salaries.slice(1),
      salaries.map((row) => ({ ...row, status: "OUT" })),
      salaries.map((row) => ({ ...row, playerId: "same" })),
      salaries.map((row) => ({ ...row, team: "CHI", gameInfo: salaries[0].gameInfo })),
      salaries.map((row) => ({ ...row, position: "QB" })),
    ]) {
      expect(cardUpload([item], gate, rows, slate)).toHaveProperty("reason");
    }
  });
});
