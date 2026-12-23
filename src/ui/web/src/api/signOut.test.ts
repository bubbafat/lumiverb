import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  API_KEY_STORAGE_KEY,
  ApiError,
  LOGOUT_WAIT_MS,
  REFUSED_RECHECK_MS,
  changePassword,
  clearApiKey,
  dismissCluster,
  followOtherTabs,
  getApiKey,
  logout,
  onSignIn,
  personOf,
  setApiKey,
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

/** A token shaped like the server's: person `sub` of account `tenant`, the `n`th issued. */
function jwt(sub: string, n = 1, tenant = "acct_1"): string {
  const part = (o: object) => btoa(JSON.stringify(o)).replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_");
  return `${part({ alg: "HS256", typ: "JWT" })}.${part({ sub, tenant_id: tenant, jti: `j${n}` })}.signature`;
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

  it("isn't reloaded by following other tabs while it waits", async () => {
    signedIn(jwt("u_robert"));
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    const answer = held<Response>();
    stubFetch(() => answer.promise);
    const out = logout();
    window.dispatchEvent(new StorageEvent("storage", { key: null }));
    window.dispatchEvent(new Event("pageshow"));
    expect(reload).not.toHaveBeenCalled();
    answer.settle(new Response(null, { status: 204 }));
    await out;
    stop();
  });

  it("is followed again when Back brings the page back from the back-forward cache", async () => {
    signedIn(jwt("u_robert"));
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    stubFetch(async () => new Response(null, { status: 204 }));
    await logout(); // left for sign-in, in a real browser
    window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true }));
    expect(reload).toHaveBeenCalledTimes(1);
    stop();
  });

  it("asks nothing of the server when nobody is signed in", async () => {
    clearApiKey();
    const calls = stubFetch(async () => json(204));
    await logout();
    expect(calls).toEqual([]);
  });
});

describe("personOf", () => {
  it("names a token's account and person, the same across refreshes", () => {
    expect(personOf(jwt("u_robert", 1))).toBe("acct_1/u_robert");
    expect(personOf(jwt("u_robert", 2))).toBe(personOf(jwt("u_robert", 1)));
    expect(personOf(jwt("u_robert", 1, "acct_2"))).not.toBe(personOf(jwt("u_robert", 1)));
    expect(personOf(jwt("u_alice"))).not.toBe(personOf(jwt("u_robert")));
    expect(personOf(jwt("u?~~~>>"))).toBe("acct_1/u?~~~>>"); // claims that need base64url's - and _
  });

  it("falls back to the token itself, and to nothing for none", () => {
    expect(personOf("lv_an_api_key")).toBe("lv_an_api_key");
    expect(personOf("a.not-base64-json!.c")).toBe("a.not-base64-json!.c");
    const [head, claims] = jwt("u_robert").split(".");
    expect(personOf(`${head}.${claims}`)).toBe(`${head}.${claims}`); // two parts: not a JWT
    expect(personOf("")).toBe("");
  });
});

describe("followOtherTabs", () => {
  /** What another tab's change to storage looks like here: the change is made, then the event comes. */
  function elsewhere(change: () => void) {
    change();
    window.dispatchEvent(new StorageEvent("storage", { key: null }));
  }

  it("reloads when another tab signs out, and not on a refresh there", () => {
    signedIn(jwt("u_robert", 1));
    const reload = vi.fn();
    const stop = followOtherTabs(reload);

    elsewhere(() => setApiKey(jwt("u_robert", 2))); // a refresh
    elsewhere(() => localStorage.setItem("lumiverb_something_else", "x"));
    expect(reload).not.toHaveBeenCalled();

    elsewhere(() => clearApiKey());
    expect(reload).toHaveBeenCalledTimes(1);

    stop();
    elsewhere(() => clearApiKey());
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reloads when someone else signs in in another tab, without signing out first", () => {
    signedIn(jwt("u_robert"));
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    elsewhere(() => setApiKey(jwt("u_robert", 5))); // the same person signing in again: nothing to do
    expect(reload).not.toHaveBeenCalled();
    elsewhere(() => setApiKey(jwt("u_alice")));
    expect(reload).toHaveBeenCalledTimes(1);
    stop();
  });

  it("checks at once, for a change made before the page started following", () => {
    signedIn(jwt("u_robert"));
    setApiKey(jwt("u_alice")); // signed in elsewhere while this tab showed a public page
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    expect(reload).toHaveBeenCalledTimes(1);
    stop();
  });

  it("on a page shown signed out, reloads when someone signs in elsewhere, and not before", () => {
    clearApiKey();
    signedIn(""); // this tab's page is for nobody
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    elsewhere(() => localStorage.setItem("lumiverb_something_else", "x"));
    expect(reload).not.toHaveBeenCalled();
    elsewhere(() => setApiKey(jwt("u_robert")));
    expect(reload).toHaveBeenCalledTimes(1);
    stop();
  });

  it("follows what this tab could store at its sign-in", () => {
    signedIn(jwt("u_robert"));
    const full = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Full", "QuotaExceededError");
    });
    signedIn(jwt("u_alice")); // couldn't be stored: Robert's token is still the one used
    full.mockRestore();
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    expect(reload).not.toHaveBeenCalled();
    stop();
  });

  it("follows this tab's own sign-in", () => {
    signedIn(jwt("u_robert"));
    signedIn(jwt("u_alice"));
    const reload = vi.fn();
    const stop = followOtherTabs(reload);
    expect(reload).not.toHaveBeenCalled();
    stop();
  });

  it("checks again when the tab is shown again, as a phone's suspended tab may have missed it", () => {
    signedIn(jwt("u_robert"));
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
  it("stores the token, then tells each listener", () => {
    clearApiKey();
    const seen: string[] = [];
    const stop = onSignIn(() => seen.push(getApiKey()));
    const gone = vi.fn();
    onSignIn(gone)();
    try {
      signedIn("tok-new");
      expect(getApiKey()).toBe("tok-new");
      expect(seen).toEqual(["tok-new"]);
      expect(gone).not.toHaveBeenCalled();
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
    setApiKey(jwt("u_robert", 1));
    const { calls, refresh, sent } = stubRefreshHeld();
    const result = dismissCluster("fc_1");
    await refreshAsked(calls);

    setApiKey(jwt("u_robert", 2));
    refresh.settle(json(401)); // the old token was used up by the other tab's refresh

    await expect(result).resolves.toEqual({ person_id: "p_1" });
    expect(getApiKey()).toBe(jwt("u_robert", 2));
    expect(sent().map((c) => c.auth)).toEqual([`Bearer ${jwt("u_robert", 1)}`, `Bearer ${jwt("u_robert", 2)}`]);
  });

  it("gives another tab's refresh a moment to arrive before signing out", async () => {
    setApiKey(jwt("u_robert", 1));
    const calls = stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") {
        // The other tab's refresh won; its token lands here just after this one is refused.
        setTimeout(() => setApiKey(jwt("u_robert", 2)), REFUSED_RECHECK_MS / 5);
        return json(401);
      }
      return calls.filter((c) => c.url.includes("fc_1")).length === 1 ? json(401) : json(200, { person_id: "p_1" });
    });
    await expect(dismissCluster("fc_1")).resolves.toEqual({ person_id: "p_1" });
    expect(getApiKey()).toBe(jwt("u_robert", 2));
  });

  it("tries a token another tab stored before refreshing, as a refresh would use it up", async () => {
    setApiKey(jwt("u_robert", 1));
    const answer = held<Response>();
    const calls = stubFetch(async () => (calls.length === 1 ? answer.promise : json(200, { person_id: "p_1" })));
    const result = dismissCluster("fc_1");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    setApiKey(jwt("u_robert", 2)); // refreshed in another tab while this request was out
    answer.settle(json(401));
    await expect(result).resolves.toEqual({ person_id: "p_1" });
    expect(calls.map((c) => c.url)).not.toContain("/v1/auth/refresh");
    expect(calls.map((c) => c.auth)).toEqual([`Bearer ${jwt("u_robert", 1)}`, `Bearer ${jwt("u_robert", 2)}`]);
  });

  it("waits for a third tab's refresh when the token another tab stored is used up too", async () => {
    setApiKey(jwt("u_robert", 1));
    const answer = held<Response>();
    const calls = stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") {
        setTimeout(() => setApiKey(jwt("u_robert", 3)), REFUSED_RECHECK_MS / 5);
        return json(401);
      }
      if (calls.length === 1) return answer.promise;
      const auth = calls[calls.length - 1].auth;
      return auth === `Bearer ${jwt("u_robert", 3)}` ? json(200, { person_id: "p_1" }) : json(401);
    });
    const result = dismissCluster("fc_1");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    setApiKey(jwt("u_robert", 2));
    answer.settle(json(401));
    await expect(result).resolves.toEqual({ person_id: "p_1" });
    expect(getApiKey()).toBe(jwt("u_robert", 3));
  });

  it("refreshes the token the server refused, not one stored since", async () => {
    setApiKey(jwt("u_robert", 1));
    const first = held<Response>();
    const calls = stubFetch(async (url) => {
      const auth = calls[calls.length - 1].auth;
      if (url === "/v1/auth/refresh") return json(401); // used up by the tab that made token 3
      if (calls.length === 1) return first.promise;
      if (auth === `Bearer ${jwt("u_robert", 2)}`) {
        setApiKey(jwt("u_robert", 3)); // a third tab refreshed token 2 while this retry was out
        return json(401);
      }
      return json(200, { person_id: "p_1" });
    });
    const result = dismissCluster("fc_1");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    setApiKey(jwt("u_robert", 2));
    first.settle(json(401));
    await expect(result).resolves.toEqual({ person_id: "p_1" });
    expect(calls.filter((c) => c.url === "/v1/auth/refresh").map((c) => c.auth)).toEqual([`Bearer ${jwt("u_robert", 2)}`]);
    expect(getApiKey()).toBe(jwt("u_robert", 3));
  });

  it("doesn't refresh when someone else signed in while the stored token's retry was out", async () => {
    setApiKey(jwt("u_robert", 1));
    const first = held<Response>();
    const calls = stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") return json(200, { access_token: jwt("u_robert", 9) });
      if (calls.length === 1) return first.promise;
      signedIn("someone-else"); // while the retry with token 2 is out
      return json(401);
    });
    const result = dismissCluster("fc_1").catch((e: unknown) => e);
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    setApiKey(jwt("u_robert", 2));
    first.settle(json(401));
    expect(((await result) as ApiError).status).toBe(401);
    expect(calls.map((c) => c.url)).not.toContain("/v1/auth/refresh");
    expect(getApiKey()).toBe("someone-else");
  });

  it("leaves someone else's sign-in alone when it arrives while a refused refresh waits", async () => {
    stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") {
        setTimeout(() => signedIn("someone-else"), REFUSED_RECHECK_MS / 5);
        return json(401);
      }
      return json(401);
    });
    const err = await dismissCluster("fc_1").catch((e: unknown) => e);
    expect((err as ApiError).status).toBe(401);
    expect(getApiKey()).toBe("someone-else");
  });

  it("stores nothing from an answer that isn't Lumiverb's, and keeps the person signed in", async () => {
    stubFetch(async (url) => (url === "/v1/auth/refresh" ? json(200, { welcome: "Sign in to the café's Wi-Fi" }) : json(401)));
    await expect(dismissCluster("fc_1")).rejects.toBeInstanceOf(TypeError);
    expect(getApiKey()).toBe("old-token");
  });

  it("signs out when the refresh is refused and nothing arrives", async () => {
    stubFetch(async () => json(401));
    const err = await dismissCluster("fc_1").catch((e: unknown) => e);
    expect((err as ApiError).status).toBe(401);
    expect(getApiKey()).toBe("");
  });

  it("doesn't sign out someone who signed in while the retry was out", async () => {
    const retry = held<Response>();
    let n = 0;
    stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") return json(200, { access_token: "new-token" });
      n += 1;
      return n === 1 ? json(401) : retry.promise;
    });
    const result = dismissCluster("fc_1").catch((e: unknown) => e);
    await vi.waitFor(() => expect(n).toBe(2));
    signedIn("someone-else");
    retry.settle(json(401));
    expect(((await result) as ApiError).status).toBe(401);
    expect(getApiKey()).toBe("someone-else");
  });

  it("retries only with the token its own refresh stored, for each request sharing it", async () => {
    let retries = 0;
    const calls = stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") return json(200, { access_token: "new-token" });
      if (calls.filter((c) => c.url === url).length === 1) return json(401);
      retries += 1;
      if (retries === 1) signedIn("someone-else"); // the first retry's answer comes as someone else signs in
      return json(200, { person_id: "p_1" });
    });
    const [a, b] = await Promise.all([dismissCluster("fc_1"), dismissCluster("fc_2")].map((p) => p.catch((e) => e)));
    const sentAs = calls.filter((c) => c.url !== "/v1/auth/refresh").map((c) => c.auth);
    expect(sentAs).not.toContain("Bearer someone-else");
    expect([a, b].filter((r) => r instanceof ApiError).map((r) => (r as ApiError).status)).toEqual([401]);
  });

  it("refreshes each token apart, not sharing one token's refresh with another's", async () => {
    setApiKey(jwt("u_robert", 1));
    const first = held<Response>();
    const calls = stubFetch(async (url) => {
      if (url === "/v1/auth/refresh") return calls.filter((c) => c.url === url).length === 1 ? first.promise : json(401);
      return json(401);
    });
    const a = dismissCluster("fc_1").catch((e: unknown) => e);
    await vi.waitFor(() => expect(calls.map((c) => c.url)).toContain("/v1/auth/refresh"));
    setApiKey(jwt("u_robert", 2));
    const b = dismissCluster("fc_2").catch((e: unknown) => e);
    await vi.waitFor(() => expect(calls.filter((c) => c.url === "/v1/auth/refresh")).toHaveLength(2));
    const refreshes = calls.filter((c) => c.url === "/v1/auth/refresh").map((c) => c.auth);
    expect(refreshes).toEqual([`Bearer ${jwt("u_robert", 1)}`, `Bearer ${jwt("u_robert", 2)}`]);
    first.settle(json(401));
    await Promise.all([a, b]);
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
    const answer = { error: { message: "Lumiverb is starting" } };
    const calls = stubFetch(async (url) => (url === "/v1/auth/refresh" ? json(502, answer) : json(401)));
    const errors = await Promise.all([dismissCluster("fc_1"), dismissCluster("fc_2")].map((p) => p.catch((e) => e)));
    expect(errors.map((e) => [(e as ApiError).status, (e as ApiError).message])).toEqual([
      [502, "Lumiverb is starting"],
      [502, "Lumiverb is starting"],
    ]);
    expect(calls.filter((c) => c.url === "/v1/auth/refresh")).toHaveLength(1);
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
