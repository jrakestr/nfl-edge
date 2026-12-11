"use server";

/**
 * Card writes go through GitHub, the same way /workflow starts a phase.
 * WORKFLOW_PASSWORD gates both. The browser never holds a database credential.
 */
import { revalidatePath } from "next/cache";
import { workflowUnlocked } from "@/lib/actions/workflow";

const REPO = "jrakestr/nfl-edge";
const WORKFLOW_FILE = "agent.yml";

type Result = { ok: true; message: string } | { ok: false; error: string };

async function dispatch(inputs: Record<string, string>): Promise<Result> {
  if (!(await workflowUnlocked())) return { ok: false, error: "Locked: enter the workflow password" };
  const gh = process.env.GITHUB_DISPATCH_TOKEN;
  if (!gh) return { ok: false, error: "GITHUB_DISPATCH_TOKEN is not set on the server" };
  const res = await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW_FILE}/dispatches`, {
    method: "POST",
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${gh}`,
      "X-GitHub-Api-Version": "2022-11-28",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: "main", inputs }),
    cache: "no-store",
  });
  if (res.status !== 204 && res.status !== 200) {
    const body = (await res.text()).slice(0, 200);
    return { ok: false, error: `GitHub refused the run (HTTP ${res.status}): ${body}` };
  }
  return { ok: true, message: "Started on GitHub. The page updates when the run finishes." };
}

export async function triggerRevalidate(week: number): Promise<Result> {
  const result = await dispatch({ command: "revalidate", week: String(week), card_id: "", decision: "keep" });
  if (result.ok) revalidatePath("/workflow");
  return result;
}

export async function triggerDecide(cardId: string, decision: "keep" | "drop"): Promise<Result> {
  if (!cardId) return { ok: false, error: "Missing card id" };
  const result = await dispatch({ command: "decide", week: "", card_id: cardId, decision });
  if (result.ok) revalidatePath("/card");
  return result;
}
