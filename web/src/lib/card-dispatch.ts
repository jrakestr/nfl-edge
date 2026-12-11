/** Values safe to send as agent.yml inputs. Rejects anything that is not a week or a card id. */

const CARD_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function weekDispatch(week: unknown): string | null {
  if (typeof week !== "number" || !Number.isInteger(week) || week < 1 || week > 22) return null;
  return String(week);
}

export function cardIdDispatch(id: unknown): string | null {
  if (typeof id !== "string" || !CARD_ID.test(id)) return null;
  return id;
}

export function decisionDispatch(decision: unknown): "keep" | "drop" | null {
  if (decision === "keep" || decision === "drop") return decision;
  return null;
}
