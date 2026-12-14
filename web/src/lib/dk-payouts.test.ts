import { describe, expect, it } from "vitest";
import { entryCap, parsePayoutHtml, payoutForPlace, prizesForScores } from "./dk-payouts";

const HTML = `
<table>
  <tr><td>1st</td><td>$750.00</td></tr>
  <tr><td>166th - 315th</td><td>$3.00</td></tr>
  <tr><td>316th - 680th</td><td>$2.00</td></tr>
  <tr><td>1401st - 4100th</td><td>$1.00</td></tr>
</table>`;

describe("dk payouts", () => {
  const bands = parsePayoutHtml(HTML);

  it("reads place bands from the contest page", () => {
    expect(bands).toEqual([
      { fromPlace: 1, toPlace: 1, amount: 750 },
      { fromPlace: 166, toPlace: 315, amount: 3 },
      { fromPlace: 316, toPlace: 680, amount: 2 },
      { fromPlace: 1401, toPlace: 4100, amount: 1 },
    ]);
    expect(payoutForPlace(bands, 176)).toBe(3);
    expect(payoutForPlace(bands, 5000)).toBe(0);
  });

  it("pays each lineup for the place it would have taken among the field", () => {
    expect(prizesForScores([250, 10], [20], bands)).toBe(750);
  });

  it("reads the entry cap from the contest name", () => {
    expect(entryCap("NFL $7.5K mini-MAX [150 Entry Max]")).toBe(150);
    expect(entryCap("NFL $2.5M Millionaire")).toBeNull();
  });
});
