import { describe, expect, it } from "vitest";
import { withEspnScore, type ScoreFields } from "./live-score";

function row(over: Partial<ScoreFields> = {}): ScoreFields {
  return { home_score: null, away_score: null, result: null, is_final: false, ...over };
}

describe("withEspnScore", () => {
  it("keeps an official final when ESPN disagrees", () => {
    const official = row({ home_score: 21, away_score: 24, result: -3, is_final: true });
    expect(withEspnScore(official, { state: "final", home_score: 20, away_score: 24 })).toEqual(official);
  });

  it("fills a finished game from ESPN and sets the home margin", () => {
    expect(withEspnScore(row(), { state: "final", home_score: 27, away_score: 24 })).toEqual({
      home_score: 27,
      away_score: 24,
      result: 3,
      is_final: true,
    });
  });

  it("shows a live score without calling the game final", () => {
    expect(withEspnScore(row(), { state: "live", home_score: 25, away_score: 38 })).toEqual({
      home_score: 25,
      away_score: 38,
      result: null,
      is_final: false,
    });
  });

  it("leaves a game alone when ESPN has not started it", () => {
    const open = row();
    expect(withEspnScore(open, { state: "pending", home_score: 0, away_score: 0 })).toEqual(open);
    expect(withEspnScore(open, null)).toEqual(open);
  });
});
