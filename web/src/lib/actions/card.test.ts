import { revalidatePath } from "next/cache";
import { workflowUnlocked } from "./workflow";
import { triggerDecide, triggerRevalidate } from "./card";

vi.mock("./workflow", () => ({ workflowUnlocked: vi.fn() }));
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }));

const CARD_ID = "11111111-1111-4111-8111-111111111111";

describe("card workflow dispatches", () => {
  const dispatch = vi.fn();
  beforeEach(() => {
    vi.stubGlobal("fetch", dispatch);
    vi.stubEnv("GITHUB_DISPATCH_TOKEN", "test-only");
    vi.mocked(workflowUnlocked).mockResolvedValue(true);
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it("rejects invalid inputs, locked sessions and missing token before dispatch", async () => {
    expect((await triggerRevalidate(23)).ok).toBe(false);
    expect((await triggerDecide("not-a-uuid", "keep")).ok).toBe(false);
    vi.mocked(workflowUnlocked).mockResolvedValueOnce(false);
    expect((await triggerRevalidate(14)).ok).toBe(false);
    vi.stubEnv("GITHUB_DISPATCH_TOKEN", "");
    expect((await triggerDecide(CARD_ID, "drop")).ok).toBe(false);
    expect(dispatch).not.toHaveBeenCalled();
  });

  it("dispatches revalidate and keep/drop through agent.yml", async () => {
    dispatch.mockResolvedValue({ status: 204 });
    expect((await triggerRevalidate(14)).ok).toBe(true);
    expect(JSON.parse(dispatch.mock.calls[0][1].body)).toEqual({
      ref: "main", inputs: { command: "revalidate", week: "14", card_id: "", decision: "keep" },
    });
    expect(revalidatePath).toHaveBeenCalledWith("/workflow");

    expect((await triggerDecide(CARD_ID, "drop")).ok).toBe(true);
    expect(JSON.parse(dispatch.mock.calls[1][1].body)).toEqual({
      ref: "main", inputs: { command: "decide", week: "", card_id: CARD_ID, decision: "drop" },
    });
    expect(revalidatePath).toHaveBeenCalledWith("/card");
  });
});
