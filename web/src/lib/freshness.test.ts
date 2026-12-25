import { ageLabel, freshnessTone, limitMinutes, staleKinds } from "./freshness";

describe("freshness badges", () => {
  it("treats the exact limit as fresh and one minute past as stale", () => {
    expect(limitMinutes("odds", true)).toBe(10);
    expect(freshnessTone(10, 10)).toBe("fresh");
    expect(freshnessTone(11, 10)).toBe("stale");
    expect(freshnessTone(null, 10)).toBe("stale");
    expect(freshnessTone(8, 10)).toBe("warn");
    expect(freshnessTone(7, 10)).toBe("fresh");
  });

  it("uses the tighter game-day window", () => {
    expect(limitMinutes("injuries", false)).toBe(360);
    expect(limitMinutes("injuries", true)).toBe(15);
    expect(staleKinds([{ kind: "injuries", ageMin: 20 }, { kind: "odds", ageMin: 5 }], true)).toEqual([
      "injuries",
    ]);
  });

  it("does not call the card stale because salaries are old", () => {
    expect(limitMinutes("salaries", true)).toBeNull();
    expect(
      staleKinds(
        [
          { kind: "odds", ageMin: 5 },
          { kind: "injuries", ageMin: 10 },
          { kind: "salaries", ageMin: 180 },
        ],
        true,
      ),
    ).toEqual([]);
  });

  it("prints age in minutes, never color alone", () => {
    expect(ageLabel(7.2)).toBe("7m");
    expect(ageLabel(null)).toBe("missing");
  });
});
