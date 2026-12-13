/** DraftKings prize chart. Place 1 is first. A score past the last paid place wins nothing. */

export type PayoutBand = {
  fromPlace: number;
  toPlace: number;
  amount: number;
};

export function parsePlaceSpan(text: string): { fromPlace: number; toPlace: number } | null {
  const nums = [...text.matchAll(/(\d+)/g)].map((m) => Number(m[1]));
  if (nums.length === 1) return { fromPlace: nums[0]!, toPlace: nums[0]! };
  if (nums.length === 2 && nums[0]! <= nums[1]!) return { fromPlace: nums[0]!, toPlace: nums[1]! };
  return null;
}

/** The prize table on a DraftKings contest-details page. Empty when the table is missing. */
export function parsePayoutHtml(html: string): PayoutBand[] {
  const out: PayoutBand[] = [];
  const re = /<tr>\s*<td>([^<]+)<\/td>\s*<td>\$([0-9,]+\.\d{2})<\/td>\s*<\/tr>/gi;
  for (const m of html.matchAll(re)) {
    const span = parsePlaceSpan(m[1] ?? "");
    if (!span) continue;
    out.push({ ...span, amount: Number((m[2] ?? "").replace(/,/g, "")) });
  }
  return out;
}

export function payoutForPlace(bands: readonly PayoutBand[], place: number): number {
  for (const b of bands) {
    if (place >= b.fromPlace && place <= b.toPlace) return b.amount;
  }
  return 0;
}

/** "150 Entry Max" in a contest name. Open fields have no cap. */
export function entryCap(name: string | null | undefined): number | null {
  const m = name?.match(/(\d[\d,]*)\s+Entry Max/i);
  if (!m) return null;
  const n = Number(m[1]!.replace(/,/g, ""));
  return Number.isFinite(n) && n > 0 ? n : null;
}

/**
 * Prize money if every score had been entered in this field.
 * A lineup's place is one more than the number of scores strictly above it,
 * counting the rest of these lineups and the field.
 */
export function prizesForScores(
  scores: readonly number[],
  field: readonly number[],
  bands: readonly PayoutBand[],
): number {
  let total = 0;
  for (const score of scores) {
    let ahead = 0;
    for (const p of field) if (p > score) ahead += 1;
    for (const p of scores) if (p > score) ahead += 1;
    total += payoutForPlace(bands, ahead + 1);
  }
  return Math.round(total * 100) / 100;
}
