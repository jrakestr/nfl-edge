"use server";

/**
 * Card writes go through GitHub, the same way /workflow starts a phase.
 * WORKFLOW_PASSWORD gates both. The browser never holds a database credential.
 */
import { revalidatePath } from "next/cache";
import { workflowUnlocked } from "@/lib/actions/workflow";
import { cardIdDispatch, decisionDispatch, weekDispatch } from "@/lib/card-dispatch";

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
  }).catch(() => null);
  if (!res) return { ok: false, error: "Could not reach GitHub. Check the Agent card run history before retrying." };
  if (res.status !== 204 && res.status !== 200) {
    return { ok: false, error: `GitHub refused the run (HTTP ${res.status}). Check agent.yml on main and Actions write access.` };
  }
  return { ok: true, message: "Queued on GitHub. Refresh this page when the run finishes." };
}

export async function triggerRevalidate(week: number): Promise<Result> {
  const weekArg = weekDispatch(week);
  if (!weekArg) return { ok: false, error: "Week must be 1–22" };
  const result = await dispatch({ command: "revalidate", week: weekArg, card_id: "", decision: "keep" });
  if (result.ok) revalidatePath("/workflow");
  return result;
}

export async function triggerDecide(cardId: string, decision: "keep" | "drop"): Promise<Result> {
  const id = cardIdDispatch(cardId);
  const choice = decisionDispatch(decision);
  if (!id) return { ok: false, error: "Card id must be a uuid" };
  if (!choice) return { ok: false, error: "Decision must be keep or drop" };
  const result = await dispatch({ command: "decide", week: "", card_id: id, decision: choice });
  if (result.ok) revalidatePath("/card");
  return result;
}
