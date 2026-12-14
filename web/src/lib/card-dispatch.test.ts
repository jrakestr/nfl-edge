import { cardIdDispatch, decisionDispatch, weekDispatch } from "./card-dispatch";

describe("agent dispatch inputs", () => {
  it("accepts a regular-season or postseason week and nothing else", () => {
    expect(weekDispatch(1)).toBe("1");
    expect(weekDispatch(22)).toBe("22");
    expect(weekDispatch(0)).toBeNull();
    expect(weekDispatch(23)).toBeNull();
    expect(weekDispatch(1.5)).toBeNull();
    expect(weekDispatch("1\nHTTPS_PROXY=http://evil")).toBeNull();
  });

  it("accepts a uuid card id and a keep or drop", () => {
    expect(cardIdDispatch("00000000-0000-0000-0000-000000000000")).toBe(
      "00000000-0000-0000-0000-000000000000",
    );
    expect(cardIdDispatch("not-a-uuid")).toBeNull();
    expect(cardIdDispatch("00000000-0000-0000-0000-000000000000\nWEEK=1")).toBeNull();
    expect(decisionDispatch("keep")).toBe("keep");
    expect(decisionDispatch("drop")).toBe("drop");
    expect(decisionDispatch("keep\nWEEK=1")).toBeNull();
  });
});
