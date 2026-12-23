import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { API_KEY_STORAGE_KEY, getApiKey, setApiKey } from "./client";
import { useFaceCrop } from "./useFaceCrop";
import { useAuthenticatedImage } from "./useAuthenticatedImage";

/** Face crops and thumbnails refresh the token on a 401 instead of signing out. */

function stubServer(statuses: number[], refreshStatus = 200) {
  const calls: { url: string; auth?: string }[] = [];
  const queue = [...statuses];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const headers = (init?.headers ?? {}) as Record<string, string>;
      calls.push({ url, auth: headers.Authorization });
      if (url === "/v1/auth/refresh") {
        return refreshStatus === 200
          ? new Response(JSON.stringify({ access_token: "new-token" }), { status: 200 })
          : new Response("{}", { status: refreshStatus });
      }
      const status = queue.shift() ?? 500;
      return status === 200 ? new Response("img", { status }) : new Response("{}", { status });
    }),
  );
  return calls;
}

const realCreateObjectURL = URL.createObjectURL;
const realRevokeObjectURL = URL.revokeObjectURL;

beforeEach(() => {
  setApiKey("old-token");
  URL.createObjectURL = vi.fn(() => "blob:crop");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  vi.unstubAllGlobals();
  URL.createObjectURL = realCreateObjectURL;
  URL.revokeObjectURL = realRevokeObjectURL;
  localStorage.clear();
});

describe("useFaceCrop", () => {
  it("refreshes on a 401 and shows the crop", async () => {
    const calls = stubServer([401, 200]);
    const { result } = renderHook(() => useFaceCrop("face_1"));
    await waitFor(() => expect(result.current.url).toBe("blob:crop"));
    expect(result.current.isLoading).toBe(false);
    expect(calls.map((c) => c.url)).toEqual(["/v1/faces/face_1/crop", "/v1/auth/refresh", "/v1/faces/face_1/crop"]);
    expect(calls[2].auth).toBe("Bearer new-token");
    expect(getApiKey()).toBe("new-token");
  });

  it("stays null without a crop", async () => {
    stubServer([404]);
    const { result } = renderHook(() => useFaceCrop("face_1"));
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.url).toBeNull();
    expect(getApiKey()).toBe("old-token");
  });

  it("signs out when the refresh fails", async () => {
    stubServer([401], 401);
    const { result } = renderHook(() => useFaceCrop("face_1"));
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.url).toBeNull();
    expect(localStorage.getItem(API_KEY_STORAGE_KEY)).toBeNull();
  });

  it("fetches nothing without a face", () => {
    const calls = stubServer([]);
    const { result } = renderHook(() => useFaceCrop(""));
    expect(result.current).toEqual({ url: null, isLoading: false });
    expect(calls).toEqual([]);
  });
});

describe("useAuthenticatedImage", () => {
  it("refreshes on a 401 instead of signing out", async () => {
    const calls = stubServer([401, 200]);
    const { result } = renderHook(() => useAuthenticatedImage("ast_1"));
    await waitFor(() => expect(result.current.url).toBe("blob:crop"));
    expect(calls[2].url).toBe("/v1/assets/ast_1/artifacts/lumiverb.preview.thumbnail");
    expect(getApiKey()).toBe("new-token");
  });

  it("asks for a preview again after the Retry-After of a 503 while it's made", async () => {
    const calls: string[] = [];
    let n = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        calls.push(url);
        return ++n === 1
          ? new Response(JSON.stringify({ error: { code: "playback_preparing", message: "", details: {} } }),
              { status: 503, headers: { "Retry-After": "1" } })
          : new Response("mp4", { status: 200 });
      }),
    );
    const { result } = renderHook(() => useAuthenticatedImage("ast_1", "lumiverb.video.preview"));
    await waitFor(() => expect(result.current.generating).toBe(true));
    await waitFor(() => expect(result.current.url).toBe("blob:crop"), { timeout: 3000 });
    expect(result.current.generating).toBe(false);
    expect(calls).toEqual(["/v1/assets/ast_1/artifacts/lumiverb.video.preview", "/v1/assets/ast_1/artifacts/lumiverb.video.preview"]);
  });
});

describe("useFaceCrop calls off a crop no longer wanted", () => {
  /** Each request held until answered; one called off first rejects with an AbortError, as a real fetch does. */
  function holdRequests() {
    const held: { url: string; signal?: AbortSignal; answer: (res: Response) => void }[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => new Promise<Response>((resolve, reject) => {
      const signal = init?.signal ?? undefined;
      const aborted = () => reject(new DOMException("The operation was aborted.", "AbortError"));
      if (signal?.aborted) return aborted(); // called off before it was sent: never sent
      signal?.addEventListener("abort", aborted);
      held.push({ url, signal, answer: resolve });
    })));
    return held;
  }

  it("when its card goes away", async () => {
    const held = holdRequests();
    const { unmount } = renderHook(() => useFaceCrop("face_1"));
    await waitFor(() => expect(held).toHaveLength(1)); // asked for once the hook's promise runs
    expect(held[0].signal?.aborted).toBe(false);
    unmount();
    expect(held[0].signal?.aborted).toBe(true);
  });

  it("when it shows another face, showing only the new one's", async () => {
    const held = holdRequests();
    const { result, rerender } = renderHook(({ id }) => useFaceCrop(id), { initialProps: { id: "face_1" } });
    await waitFor(() => expect(held).toHaveLength(1));
    rerender({ id: "face_2" });
    await waitFor(() => expect(held).toHaveLength(2));
    expect(held.map((h) => [h.url, h.signal?.aborted])).toEqual([["/v1/faces/face_1/crop", true], ["/v1/faces/face_2/crop", false]]);
    held[1].answer(new Response("img", { status: 200 }));
    await waitFor(() => expect(result.current.url).toBe("blob:crop"));
    expect(result.current.isLoading).toBe(false);
  });

  it("without signing out when its card goes away during a token refresh", async () => {
    const held = holdRequests();
    const { unmount } = renderHook(() => useFaceCrop("face_1"));
    await waitFor(() => expect(held).toHaveLength(1));
    held[0].answer(new Response("{}", { status: 401 }));
    await waitFor(() => expect(held.map((h) => h.url)).toContain("/v1/auth/refresh"));
    unmount();
    const refresh = held.find((h) => h.url === "/v1/auth/refresh")!;
    expect(refresh.signal).toBeUndefined(); // shared by every request waiting on it: no one card's to call off
    refresh.answer(new Response(JSON.stringify({ access_token: "new-token" }), { status: 200 }));
    await waitFor(() => expect(getApiKey()).toBe("new-token"));
    expect(localStorage.getItem(API_KEY_STORAGE_KEY)).toBe("new-token"); // still signed in
    expect(held.filter((h) => h.url === "/v1/faces/face_1/crop")).toHaveLength(1); // its retry was never sent
  });
});
