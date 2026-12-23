import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  API_KEY_STORAGE_KEY,
  ApiError,
  LOGOUT_WAIT_MS,
  SIGNED_IN_KEY,
  changePassword,
  clearApiKey,
  dismissCluster,
  followOtherTabs,
  getApiKey,
  logout,
  onSignIn,
  setApiKey,
  signInMark,
  signedIn,
} from "./client";

/** Signing out forgets the token at once and reaches the other tabs, and a late answer doesn't sign anyone back in. */

type Call = { url: string; auth?: string; keepalive?: boolean };

function json(status: number, body?: unknown): Response {
  return new Response(JSON.stringify(body ?? {}), { status, headers: { "Content-Type": "application/json" } });
}

/** Stub fetch: each call answers with what the handler gives, and is recorded. */
function stubFetch(handle: (url: string) => Promise<Response>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const headers = (init.headers ?? {}) as Record<string, string>;
      calls.push({ url, auth: headers.Authorization, keepalive: init.keepalive });
      return handle(url);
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

const endedSession = (token: string) =>
  expect.objectContaining({ url: "/v1/auth/logout", auth: `Bearer ${token}`, keepalive: true });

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
    expect(calls).toEqual([endedSession("old-token")]);
  });

  it("waits a few seconds at most for a server that doesn't answer, leaving the request to go on", async () => {
    vi.useFakeTimers();
    stubFetch(() => new Promise<Response>(() => {}));

    let done = false;
    const out = logout().then(() => (done = true));
    await vi.advanceTimersByTimeAsync(LOGOUT_WAIT_MS - 1);
    expect(done).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await out;
    expect(done).toBe(true);
  });

  it("goes on when the server can't be reached", async () => {
    stubFetch(async () => {
      throw new TypeError("Failed to fetch");
    });
    await expect(logout()).resolves.toBeUndefined();
    expect(getApiKey()).toBe("");
  });

  it("asks nothing of the server when nobody is signed in", async () => {
    clearApiKey();
    const calls = stubFetch(async () => json(204));
    await logout();
    expect(calls).toEqual([]);
  });
});

describe("followOtherTabs", () => {
  /** What another tab's change to storage looks like here: the change is made, then the event comes. */
  function elsewhere(change: () => void) {
    change();
    window.dispatchEvent(new StorageEvent("storage", { key: null }));
  }

  it("reloads when another tab signs out, or signs in, and only then", () => {
    signedIn("tok-a");
    const reload = vi.fn();
    const stop = followOtherTabs(reload);

    elsewhere(() => setApiKey("tok-b")); // a refresh
    elsewhere(() => localStorage.setItem("lumiverb_something_else", "x"));
    expect(reload).not.toHaveBeenCalled();

    elsewhere(() => clearApiKey());
    expect(reload).toHaveBeenCalledTimes(1);

    stop();
    elsewhere(() => clearApiKey());
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reloads when someone signs in in another tab, without signing out first", () => {
    signedIn("tok-a");
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    elsewhere(() => signedIn("tok-someone-else"));
    expect(reload).toHaveBeenCalledTimes(1);
    stop();
  });

  it("checks again when the tab is shown again, as a phone's suspended tab may have missed it", () => {
    signedIn("tok-a");
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    let shown: DocumentVisibilityState = "hidden";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => shown);

    clearApiKey(); // with no storage event
    document.dispatchEvent(new Event("visibilitychange"));
    expect(reload).not.toHaveBeenCalled();
    shown = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    expect(reload).toHaveBeenCalledTimes(1);

    window.dispatchEvent(new Event("pageshow")); // back from the back-forward cache
    expect(reload).toHaveBeenCalledTimes(2);
    stop();
    vi.restoreAllMocks();
  });
});

describe("signedIn", () => {
  it("stores the token and a new mark, then tells each listener", () => {
    clearApiKey();
    const before = signInMark();
    const seen: string[] = [];
    const stop = onSignIn(() => seen.push(getApiKey()));
    const gone = vi.fn();
    onSignIn(gone)();
    try {
      signedIn("tok-new");
      expect(getApiKey()).toBe("tok-new");
      expect(localStorage.getItem(SIGNED_IN_KEY)).not.toBe(before);
      expect(seen).toEqual(["tok-new"]);
      expect(gone).not.toHaveBeenCalled();

      const first = signInMark();
      signedIn("tok-new");
      expect(signInMark()).not.toBe(first);
    } finally {
      stop();
    }
  });
});

describe("a 401's refresh", () => {
  /** The first request gets 401, the refresh is held until settled, and a retry answers 200. */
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
    return { calls, refresh, sent: () => calls.filter((c) => c.url.includes("fc_1")) };
  }

  async function refreshAsked(calls: Call[]) {
    await vi.waitFor(() => expect(calls.map((c) => c.url)).toContain("/v1/auth/refresh"));
  }

  it("doesn't sign back in after a sign-out, and ends the session it made", async () => {
    const { calls, refresh, sent } = stubRefreshHeld();
    const result = dismissCluster("fc_1").catch((e: unknown) => e);
    await refreshAsked(calls);

    clearApiKey(); // signed out meanwhile
    refresh.settle(json(200, { access_token: "late-token" }));

    expect(((await result) as ApiError).status).toBe(401);
    expect(getApiKey()).toBe("");
    await vi.waitFor(() => expect(calls).toContainEqual(endedSession("late-token")));
    expect(sent()).toHaveLength(1);
  });

  it("keeps a sign-in made meanwhile, and doesn't send the request as that person", async () => {
    const { calls, refresh, sent } = stubRefreshHeld();
    const result = dismissCluster("fc_1").catch((e: unknown) => e);
    await refreshAsked(calls);

    signedIn("someone-else");
    refresh.settle(json(200, { access_token: "late-token" }));

    expect(((await result) as ApiError).status).toBe(401);
    expect(getApiKey()).toBe("someone-else");
    expect(sent().map((c) => c.auth)).toEqual(["Bearer old-token"]);
    await vi.waitFor(() => expect(calls).toContainEqual(endedSession("late-token")));
  });

  it("goes on with a token another tab's refresh stored meanwhile", async () => {
    const { calls, refresh, sent } = stubRefreshHeld();
    const result = dismissCluster("fc_1");
    await refreshAsked(calls);

    setApiKey("refreshed-elsewhere");
    refresh.settle(json(401)); // the old token was used up by the other tab's refresh

    await expect(result).resolves.toEqual({ person_id: "p_1" });
    expect(getApiKey()).toBe("refreshed-elsewhere");
    expect(sent().map((c) => c.auth)).toEqual(["Bearer old-token", "Bearer refreshed-elsewhere"]);
  });

  it("doesn't refresh or retry when someone signed in while the request was out", async () => {
    const answer = held<Response>();
    const calls = stubFetch(async (url) => (url.includes("fc_1") ? answer.promise : json(500)));
    const result = dismissCluster("fc_1").catch((e: unknown) => e);
    await vi.waitFor(() => expect(calls).toHaveLength(1));

    signedIn("someone-else");
    answer.settle(json(401));

    expect(((await result) as ApiError).status).toBe(401);
    expect(getApiKey()).toBe("someone-else");
    expect(calls.map((c) => c.url)).toEqual(["/v1/faces/clusters/fc_1/dismiss"]);
  });

  it("keeps the person signed in when the refresh can't reach the server", async () => {
    stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") throw new TypeError("Failed to fetch");
      return json(401);
    });
    await expect(dismissCluster("fc_1")).rejects.toBeInstanceOf(TypeError);
    expect(getApiKey()).toBe("old-token");
  });

  it("keeps the person signed in when the server answers the refresh with an error of its own", async () => {
    const calls = stubFetch(async (url) => (url === "/v1/auth/refresh" ? json(502) : json(401)));
    const err = await dismissCluster("fc_1").catch((e: unknown) => e);
    expect((err as ApiError).status).toBe(502);
    expect(getApiKey()).toBe("old-token");
    expect(calls.map((c) => c.url)).not.toContain("/v1/auth/logout");
  });
});

describe("changePassword", () => {
  function stubPassword() {
    const answer = held<Response>();
    const calls = stubFetch(async (url) =>
      url === "/v1/me/password" ? answer.promise : new Response(null, { status: 204 }),
    );
    return { calls, answer };
  }

  it("keeps the new session it's given", async () => {
    const { answer } = stubPassword();
    const out = changePassword("old pw", "new pw");
    answer.settle(json(200, { access_token: "after-change", api_keys_revoked: 0 }));
    await out;
    expect(getApiKey()).toBe("after-change");
  });

  it("doesn't sign back in when signed out while it was out, and ends the session it was given", async () => {
    const { calls, answer } = stubPassword();
    const out = changePassword("old pw", "new pw");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    clearApiKey();
    answer.settle(json(200, { access_token: "after-change", api_keys_revoked: 0 }));
    await out;
    expect(getApiKey()).toBe("");
    await vi.waitFor(() => expect(calls).toContainEqual(endedSession("after-change")));
  });

  it("leaves a sign-in made meanwhile as it is", async () => {
    const { calls, answer } = stubPassword();
    const out = changePassword("old pw", "new pw");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    signedIn("someone-else");
    answer.settle(json(200, { access_token: "after-change", api_keys_revoked: 0 }));
    await out;
    expect(getApiKey()).toBe("someone-else");
    await vi.waitFor(() => expect(calls).toContainEqual(endedSession("after-change")));
  });
});
