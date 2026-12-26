import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getApiKey, getAsset, getPlayback, setApiKey } from "./client";

const fetched = vi.fn();
const said = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

beforeEach(() => {
  vi.stubGlobal("fetch", fetched);
  setApiKey("someone");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  localStorage.clear();
});

describe("a public page's photo, with someone signed in here", () => {
  it("is asked for as a visitor asks, and as them anywhere else", async () => {
    fetched.mockImplementation(async () => said(200, {}));
    const key = () => new Headers(fetched.mock.lastCall![1]?.headers).get("Authorization");
    for (const [ask, path] of [[getAsset, ""], [getPlayback, "/playback"]] as const) {
      await ask("ast_1", undefined, "col_1");
      expect([fetched.mock.lastCall![0], key()]).toEqual([`/v1/assets/ast_1${path}?public_project_id=col_1`, null]);
      await ask("ast_1", "lib_1");
      expect([fetched.mock.lastCall![0], key()]).toEqual([`/v1/assets/ast_1${path}?public_library_id=lib_1`, null]);
      await ask("ast_1");
      expect([fetched.mock.lastCall![0], key()]).toEqual([`/v1/assets/ast_1${path}`, "Bearer someone"]);
    }
  });

  it("refused, doesn't sign them out", async () => {
    fetched.mockImplementation(async () => said(401, { error: { code: "unauthorized", message: "Not public" } }));
    await expect(getAsset("ast_1", undefined, "col_1")).rejects.toThrow("Not public");
    expect(fetched).toHaveBeenCalledTimes(1);
    expect(getApiKey()).toBe("someone");
  });
});
