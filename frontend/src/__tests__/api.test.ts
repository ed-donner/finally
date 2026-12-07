import { api, ApiError } from "@/lib/api";
import { snapshotsToPoints } from "@/components/PnlChart";

vi.mock("lightweight-charts", () => ({}));

afterEach(() => vi.unstubAllGlobals());

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn().mockResolvedValue({
    status,
    ok: status >= 200 && status < 300,
    json: () => Promise.resolve(body),
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("api", () => {
  it("posts trades as JSON", async () => {
    const fetchMock = mockFetch(200, { trade: {}, portfolio: {} });
    await api.trade("AAPL", "buy", 10);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/portfolio/trade",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ ticker: "AAPL", side: "buy", quantity: 10 }) }),
    );
  });

  it("surfaces the FastAPI detail string on 400", async () => {
    mockFetch(400, { detail: "Insufficient cash" });
    await expect(api.trade("AAPL", "buy", 1e9)).rejects.toEqual(new ApiError("Insufficient cash", 400));
  });

  it("surfaces the first validation message on 422", async () => {
    mockFetch(422, { detail: [{ msg: "Input should be greater than 0" }] });
    await expect(api.trade("AAPL", "buy", 0)).rejects.toThrow("Input should be greater than 0");
  });

  it("handles 204 on delete", async () => {
    mockFetch(204, null);
    await expect(api.removeTicker("AAPL")).resolves.toBeUndefined();
  });
});

describe("snapshotsToPoints", () => {
  it("converts ISO timestamps to ascending unique seconds", () => {
    expect(
      snapshotsToPoints([
        { total_value: 10000, recorded_at: "2026-12-03T14:00:00Z" },
        { total_value: 10010, recorded_at: "2026-12-03T14:00:00.500Z" },
        { total_value: 10020, recorded_at: "2026-12-03T14:00:30Z" },
      ]),
    ).toEqual([
      { time: 1796306400, value: 10010 },
      { time: 1796306430, value: 10020 },
    ]);
  });
});
