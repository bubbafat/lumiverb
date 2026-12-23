import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  API_KEY_STORAGE_KEY,
  ApiError,
  LOGOUT_WAIT_MS,
  clearApiKey,
  dismissCluster,
  followSignOutElsewhere,
  getApiKey,
  logout,
  onSignIn,
  setApiKey,
  signedIn,
} from "./client";

/** Signing out forgets the token at once, reaches the other tabs, and isn't undone by a refresh still out. */

type Call = { url: string; auth?: string; signal?: AbortSignal | null };

function json(status: number, body?: unknown): Response {
  return new Response(JSON.stringify(body ?? {}), { status, headers: { "Content-Type": "application/json" } });
}

/** Stub fetch: each URL answers with what its handler gives; every call is recorded. */
function stubFetch(handle: (url: string, init: RequestInit) => Promise<Response>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const headers = (init.headers ?? {}) as Record<string, string>;
      calls.push({ url, auth: headers.Authorization, signal: init.signal });
      return handle(url, init);
    }),
  );
  return calls;
}

/** A promise and the function that settles it. */
function held<T>(): { promise: Promise<T>; settle: (value: T) => void } {
  let settle!: (value: T) => void;
  const promise = new Promise<T>((resolve) => (settle = resolve));
  return { promise, settle };
}

beforeEach(() => setApiKey("old-token"));

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("logout", () => {
  it("forgets the token before the server answers, and ends that token's session", async () => {
    const answer = held<Response>();
    const calls = stubFetch(() => answer.promise);

    const out = logout();
    expect(getApiKey()).toBe("");
    expect(localStorage.getItem(API_KEY_STORAGE_KEY)).toBeNull();

    answer.settle(new Response(null, { status: 204 }));
    await out;
    expect(calls).toEqual([expect.objectContaining({ url: "/v1/auth/logout", auth: "Bearer old-token" })]);
  });

  it("waits a few seconds at most for a server that doesn't answer", async () => {
    vi.useFakeTimers();
    const calls = stubFetch(
      (_url, init) =>
        new Promise<Response>((_resolve, reject) =>
          init.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError"))),
        ),
    );

    let done = false;
    const out = logout().then(() => (done = true));
    await vi.advanceTimersByTimeAsync(LOGOUT_WAIT_MS - 1);
    expect(done).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await out;
    expect(done).toBe(true);
    expect(calls[0].signal?.aborted).toBe(true);
  });

  it("asks nothing of the server when nobody is signed in", async () => {
    clearApiKey();
    const calls = stubFetch(async () => json(204));
    await logout();
    expect(calls).toEqual([]);
  });
});

describe("followSignOutElsewhere", () => {
  function storage(key: string, oldValue: string | null, newValue: string | null) {
    window.dispatchEvent(new StorageEvent("storage", { key, oldValue, newValue }));
  }

  it("reloads when another tab signs out, and only then", () => {
    const reload = vi.fn();
    const stop = followSignOutElsewhere(reload);

    storage(API_KEY_STORAGE_KEY, "tok-a", "tok-b"); // a refresh
    storage(API_KEY_STORAGE_KEY, null, "tok-a"); // a sign-in
    storage("lumiverb_something_else", "x", null);
    expect(reload).not.toHaveBeenCalled();

    storage(API_KEY_STORAGE_KEY, "tok-a", null);
    expect(reload).toHaveBeenCalledTimes(1);

    stop();
    storage(API_KEY_STORAGE_KEY, "tok-b", null);
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

describe("signedIn", () => {
  it("stores the token, then tells each listener", () => {
    clearApiKey();
    const seen: string[] = [];
    const stop = onSignIn(() => seen.push(getApiKey()));
    const gone = vi.fn();
    onSignIn(gone)();

    signedIn("tok-new");
    expect(getApiKey()).toBe("tok-new");
    expect(seen).toEqual(["tok-new"]);
    expect(gone).not.toHaveBeenCalled();
    stop();
  });
});

describe("a refresh still out", () => {
  /** The first request gets 401; the refresh is held until settled; a retry answers 200. */
  function stubRefreshHeld() {
    const refresh = held<Response>();
    let first = true;
    const calls = stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") return refresh.promise;
      if (url === "/v1/auth/logout") return new Response(null, { status: 204 });
      if (first) {
        first = false;
        return json(401);
      }
      return json(200, { person_id: "p_1" });
    });
    return { calls, refresh };
  }

  it("doesn't sign back in after a sign-out, and ends the session it made", async () => {
    const { calls, refresh } = stubRefreshHeld();
    const result = dismissCluster("fc_1").catch((e: unknown) => e);
    await vi.waitFor(() => expect(calls.map((c) => c.url)).toContain("/v1/auth/refresh"));

    clearApiKey(); // signed out meanwhile
    refresh.settle(json(200, { access_token: "late-token" }));

    const err = await result;
    expect((err as ApiError).status).toBe(401);
    expect(getApiKey()).toBe("");
    await vi.waitFor(() =>
      expect(calls).toContainEqual(expect.objectContaining({ url: "/v1/auth/logout", auth: "Bearer late-token" })),
    );
    expect(calls.filter((c) => c.url.includes("fc_1"))).toHaveLength(1);
  });

  it("keeps a token stored meanwhile, and goes on with it", async () => {
    const { calls, refresh } = stubRefreshHeld();
    const result = dismissCluster("fc_1");
    await vi.waitFor(() => expect(calls.map((c) => c.url)).toContain("/v1/auth/refresh"));

    setApiKey("someone-else"); // signed in again meanwhile
    refresh.settle(json(200, { access_token: "late-token" }));

    await expect(result).resolves.toEqual({ person_id: "p_1" });
    expect(getApiKey()).toBe("someone-else");
    const retried = calls.filter((c) => c.url.includes("fc_1"));
    expect(retried.map((c) => c.auth)).toEqual(["Bearer old-token", "Bearer someone-else"]);
    await vi.waitFor(() =>
      expect(calls).toContainEqual(expect.objectContaining({ url: "/v1/auth/logout", auth: "Bearer late-token" })),
    );
  });
});
