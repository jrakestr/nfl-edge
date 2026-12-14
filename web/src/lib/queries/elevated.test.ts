import { describe, expect, it } from "vitest";
import { computeElevated, type DepthRow } from "./elevated";

const SNAP = "2026-12-10 12:00:00+00";

const SAMPLE: DepthRow[] = [
  { team: "DET", position: "RB", player_id: "rb1", depth_rank: 1, full_name: "Jahmyr Gibbs", dt: SNAP },
  { team: "DET", position: "RB", player_id: "rb2", depth_rank: 2, full_name: "David Montgomery", dt: SNAP },
  { team: "DET", position: "RB", player_id: "rb3", depth_rank: 3, full_name: "Craig Reynolds", dt: SNAP },
  { team: "DET", position: "WR", player_id: "wr1", depth_rank: 1, full_name: "Amon-Ra St. Brown", dt: SNAP },
  { team: "DET", position: "WR", player_id: "wr2", depth_rank: 2, full_name: "Jameson Williams", dt: SNAP },
];

describe("computeElevated", () => {
  it("elevates rank 2 when starter is out and not rank 3 while rank 2 is active", () => {
    const out = computeElevated(SAMPLE, new Set(["rb1"]));
    expect(out.get("rb2")).toEqual({ reason: "RB1 Jahmyr Gibbs out", depthAsOf: SNAP });
    expect(out.has("rb3")).toBe(false);
    expect(out.has("wr2")).toBe(false);
  });

  it("elevates rank 3 only when both rank 1 and rank 2 are out", () => {
    const out = computeElevated(SAMPLE, new Set(["rb1", "rb2"]));
    expect(out.get("rb2")).toEqual({ reason: "RB1 Jahmyr Gibbs out", depthAsOf: SNAP });
    expect(out.get("rb3")).toEqual({ reason: "RB1 Jahmyr Gibbs out", depthAsOf: SNAP });
  });

  it("returns empty when no player is out", () => {
    expect(computeElevated(SAMPLE, new Set()).size).toBe(0);
  });

  it("ignores rank 2 when a player has no starter above them", () => {
    const orphan: DepthRow[] = [
      { team: "KC", position: "TE", player_id: "te2", depth_rank: 2, full_name: "Noah Gray", dt: SNAP },
    ];
    expect(computeElevated(orphan, new Set(["someone"])).size).toBe(0);
  });
});
