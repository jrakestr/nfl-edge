import { loadCard } from "@/lib/queries/card";
import { GET } from "./route";

vi.mock("@/lib/queries/card", () => ({ loadCard: vi.fn() }));
const id = "a48c5cbb-deab-435e-8219-8b01846ddba4";
const request = () => new Request(`https://example.org/card/download?week=14&card=${id}`);

describe("published card download", () => {
  it("rechecks a previously valid request and refuses changed or blocked exports", async () => {
    const data = {
      gate: { runId: "7e75add9", now: 0, blocked: [] }, slate: "2026_14_main",
      run: null, grades: null, items: [], snapshot: { gameDay: true, missing: false, rows: [] },
    };
    const upload = { orchestrationId: id, csv: "QB,RB,RB,WR,WR,WR,TE,FLEX,DST\r\n1,2,3,4,5,6,7,8,9\r\n" };
    vi.mocked(loadCard)
      .mockResolvedValueOnce({ ...data, upload })
      .mockResolvedValueOnce({ ...data, upload: null })
      .mockResolvedValueOnce({ ...data, upload: { reason: "Kickoff passed" } })
      .mockResolvedValueOnce({ ...data, upload: { ...upload, orchestrationId: "other" } });
    const result = await GET(request());
    expect(result.status).toBe(200);
    expect(result.headers.get("cache-control")).toMatch(/no-store/);
    expect(result.headers.get("content-disposition")).toContain("dk_upload_2026_14_main_7e75add9_card.csv");
    expect(await result.text()).toBe(upload.csv);
    for (let i = 0; i < 3; i++) expect((await GET(request())).status).toBe(409);
    expect((await GET(new Request("https://example.org/card/download?week=99"))).status).toBe(400);
    expect(loadCard).toHaveBeenCalledTimes(4);
  });
});
