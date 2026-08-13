import { describe, it, expect, vi, afterEach } from "vitest";
import { getModels, createBatch } from "./api.js";

function stubFetch(payload, { ok = true } = {}) {
  const fetchMock = vi.fn(async () => ({
    ok,
    status: ok ? 200 : 500,
    text: async () => "boom",
    json: async () => payload,
  }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("getModels", () => {
  it("GETs /api/models and returns the payload", async () => {
    const payload = { provider: "openrouter", default: "x", models: [] };
    const fetchMock = stubFetch(payload);

    await expect(getModels()).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith("/api/models");
  });

  it("rejects on a non-ok response", async () => {
    stubFetch(null, { ok: false });
    await expect(getModels()).rejects.toThrow(/500/);
  });
});

describe("createBatch", () => {
  it("sends the chosen model", async () => {
    const fetchMock = stubFetch({ batch_id: "b1" });

    await createBatch({ selfCheck: true, meta: { title: "T" },
                        model: "openai/gpt-5.1" });

    const body = JSON.parse(fetchMock.mock.calls[0][1].body);
    expect(body).toEqual({
      self_check: true, meta: { title: "T" }, model: "openai/gpt-5.1",
    });
  });

  it("sends null when no model was chosen, so the server decides", async () => {
    const fetchMock = stubFetch({ batch_id: "b1" });

    await createBatch({ selfCheck: false, meta: {} });

    expect(JSON.parse(fetchMock.mock.calls[0][1].body).model).toBeNull();
  });
});
