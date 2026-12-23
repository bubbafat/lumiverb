import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthenticatedImage } from "./useAuthenticatedImage";
import { setApiKey } from "./client";
import { PREVIEW, THUMBNAIL, VIDEO_PREVIEW } from "../lib/names";

/** Each request, held until answered: its address, its signal, and how to answer it. Like a real fetch, a request
 * called off before its answer rejects with an AbortError. */
interface Held { url: string; signal: AbortSignal | undefined; answer: (res: Response) => void }
let held: Held[] = [];
const fetchMock = vi.fn((url: string, init?: RequestInit) => new Promise<Response>((resolve, reject) => {
  // A report of requests that got no answer is taken at once, so the reporter is never left waiting on one.
  if (url === "/v1/me/failed-requests") return resolve(new Response(null, { status: 204 }));
  const signal = init?.signal ?? undefined;
  const aborted = () => reject(new DOMException("The operation was aborted.", "AbortError"));
  if (signal?.aborted) return aborted();
  signal?.addEventListener("abort", aborted);
  held.push({ url, signal, answer: resolve });
}));

const picture = () => new Response(new Blob(["webp"], { type: "image/webp" }), { status: 200 });
const urlOf = (id: string, type = THUMBNAIL) => `/v1/assets/${id}/artifacts/${type}`;

beforeEach(() => {
  held = [];
  vi.stubGlobal("fetch", fetchMock);
  setApiKey("tok");
  let n = 0;
  vi.spyOn(URL, "createObjectURL").mockImplementation(() => `blob:picture-${++n}`);
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
});

afterEach(() => {
  vi.useRealTimers();
  fetchMock.mockClear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("useAuthenticatedImage", () => {
  it("shows a picture still wanted", async () => {
    const { result } = renderHook(() => useAuthenticatedImage("ast_1"));
    expect(held.map((h) => h.url)).toEqual([urlOf("ast_1")]);
    act(() => held[0].answer(picture()));
    await waitFor(() => expect(result.current.url).toBe("blob:picture-1"));
    expect(result.current.error).toBeNull();
  });

  it("calls off a download no longer wanted: its cell scrolled away", async () => {
    const { unmount } = renderHook(() => useAuthenticatedImage("ast_1"));
    const [first] = held;
    expect(first.signal?.aborted).toBe(false);
    unmount();
    expect(first.signal?.aborted).toBe(true);
  });

  it("calls off the last one when it moves on to another, and shows only the new one", async () => {
    const { result, rerender } = renderHook(({ id }) => useAuthenticatedImage(id, PREVIEW), { initialProps: { id: "ast_1" } });
    rerender({ id: "ast_2" });
    expect(held.map((h) => [h.url, h.signal?.aborted])).toEqual([[urlOf("ast_1", PREVIEW), true], [urlOf("ast_2", PREVIEW), false]]);
    act(() => held[1].answer(picture()));
    await waitFor(() => expect(result.current.url).toBe("blob:picture-1"));
    expect(result.current.error).toBeNull(); // the one called off isn't an error
  });

  it("calls off a hover's video preview when the hover ends", async () => {
    const { rerender } = renderHook(({ on }) => useAuthenticatedImage("ast_1", VIDEO_PREVIEW, { enabled: on }), { initialProps: { on: true } });
    rerender({ on: false });
    expect(held[0].signal?.aborted).toBe(true);
  });

  it("stops asking again for a video preview being made once the hover ends", async () => {
    vi.useFakeTimers();
    const { result, rerender } = renderHook(({ on }) => useAuthenticatedImage("ast_1", VIDEO_PREVIEW, { enabled: on }), { initialProps: { on: true } });
    await act(async () => held[0].answer(new Response(null, { status: 503, headers: { "Retry-After": "2" } })));
    expect(result.current.generating).toBe(true); // waiting two seconds to ask again
    rerender({ on: false });
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(fetchMock.mock.calls.filter(([url]) => url === urlOf("ast_1", VIDEO_PREVIEW))).toHaveLength(1);
  });

  it("calls off a public page's download too", async () => {
    const { unmount } = renderHook(() => useAuthenticatedImage("ast_1", THUMBNAIL, { isPublic: true, publicProjectId: "prj_1" }));
    expect(held[0].url).toBe(`${urlOf("ast_1")}?public_project_id=prj_1`);
    unmount();
    expect(held[0].signal?.aborted).toBe(true);
  });

  it("doesn't report one it called off as a request that got no answer", async () => {
    const first = renderHook(() => useAuthenticatedImage("ast_1"));
    first.unmount();
    const second = renderHook(() => useAuthenticatedImage("ast_2"));
    act(() => held[1].answer(picture()));
    await waitFor(() => expect(second.result.current.url).not.toBeNull());
    expect(fetchMock.mock.calls.map(([url]) => url)).not.toContain("/v1/me/failed-requests");
  });
});
