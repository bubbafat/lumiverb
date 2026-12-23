import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthenticatedImage } from "./useAuthenticatedImage";
import { clearApiKey, setApiKey, signedIn } from "./client";
import { forgetPictures } from "./pictureMemory";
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
/** A picture as a server sends one: image bytes with an image type. (jsdom's Blob reaches Response as text.) */
const webp = () => new Response(new Uint8Array([82, 73, 70, 70]), { status: 200, headers: { "Content-Type": "image/webp" } });
const asked = (id: string, type: string = THUMBNAIL) => fetchMock.mock.calls.filter(([url]) => url.startsWith(urlOf(id, type))).length;

/** Shows a picture once, so the tab has it. */
async function showOnce(id: string, type: Parameters<typeof useAuthenticatedImage>[1] = THUMBNAIL, options = {}) {
  const shown = renderHook(() => useAuthenticatedImage(id, type, options));
  act(() => held[held.length - 1].answer(webp()));
  await waitFor(() => expect(shown.result.current.url).not.toBeNull());
  return shown;
}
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

describe("useAuthenticatedImage, pictures this tab has shown", () => {
  it("shows one again at once: no request, and no loading state even on the first draw", async () => {
    await showOnce("ast_1");
    const loading: boolean[] = [];
    const again = renderHook(() => {
      const shown = useAuthenticatedImage("ast_1");
      loading.push(shown.isLoading);
      return shown;
    });
    expect(asked("ast_1")).toBe(1);
    expect(loading.every((l) => !l)).toBe(true);
    expect(again.result.current.url).toBe("blob:picture-2");  // its own object URL
    expect(again.result.current.error).toBeNull();
  });

  it("moves to a kept picture at once, from one that failed or one still being made", async () => {
    await showOnce("ast_1", PREVIEW);
    const viewer = renderHook(({ id }) => useAuthenticatedImage(id, PREVIEW), { initialProps: { id: "ast_9" } });
    act(() => held[held.length - 1].answer(new Response("missing", { status: 404 })));
    await waitFor(() => expect(viewer.result.current.error).not.toBeNull());
    viewer.rerender({ id: "ast_1" });
    expect(viewer.result.current).toMatchObject({ error: null, isLoading: false, generating: false });
    expect(viewer.result.current.url).not.toBeNull();
    viewer.rerender({ id: "ast_8" });
    await act(async () => held[held.length - 1].answer(new Response(null, { status: 503, headers: { "Retry-After": "2" } })));
    expect(viewer.result.current).toMatchObject({ isLoading: true, generating: true });
    viewer.rerender({ id: "ast_1" });
    expect(viewer.result.current).toMatchObject({ error: null, isLoading: false, generating: false });
    expect(asked("ast_1", PREVIEW)).toBe(1);
  });

  it("keeps a preview too, the lightbox's Back", async () => {
    await showOnce("ast_1", PREVIEW);
    renderHook(() => useAuthenticatedImage("ast_1", PREVIEW));
    expect(asked("ast_1", PREVIEW)).toBe(1);
  });

  it("asks again for a video's preview", async () => {
    await showOnce("ast_1", VIDEO_PREVIEW);
    renderHook(() => useAuthenticatedImage("ast_1", VIDEO_PREVIEW));
    expect(asked("ast_1", VIDEO_PREVIEW)).toBe(2);
  });

  it("keeps a public page's apart from a signed-in page's", async () => {
    await showOnce("ast_1");
    renderHook(() => useAuthenticatedImage("ast_1", THUMBNAIL, { isPublic: true, publicProjectId: "prj_1" }));
    expect(held[held.length - 1].url).toBe(`${urlOf("ast_1")}?public_project_id=prj_1`);
    act(() => held[held.length - 1].answer(webp()));
    await waitFor(() => expect(asked("ast_1")).toBe(2));
    renderHook(() => useAuthenticatedImage("ast_1", THUMBNAIL, { isPublic: true, publicProjectId: "prj_1" }));
    expect(asked("ast_1")).toBe(2);
  });

  it("revokes each cell's own URL when it goes, and letting pictures go revokes none", async () => {
    const first = await showOnce("ast_1");
    const second = renderHook(() => useAuthenticatedImage("ast_1"));
    const revoke = vi.mocked(URL.revokeObjectURL);
    forgetPictures();
    expect(revoke).not.toHaveBeenCalled();
    second.unmount();
    expect(revoke.mock.calls).toEqual([["blob:picture-2"]]);
    first.unmount();
    expect(revoke.mock.calls).toEqual([["blob:picture-2"], ["blob:picture-1"]]);
  });

  it("asks again once the tab has let it go", async () => {
    await showOnce("ast_1");
    forgetPictures();
    renderHook(() => useAuthenticatedImage("ast_1"));
    expect(asked("ast_1")).toBe(2);
  });

  it("never keeps a failure, an answer that isn't a picture, or one called off", async () => {
    const failed = renderHook(() => useAuthenticatedImage("ast_1"));
    act(() => held[0].answer(new Response("missing", { status: 404 })));
    await waitFor(() => expect(failed.result.current.error).not.toBeNull());
    const page = renderHook(() => useAuthenticatedImage("ast_2"));
    act(() => held[1].answer(new Response("<html>", { status: 200, headers: { "Content-Type": "text/html" } })));
    await waitFor(() => expect(page.result.current.url).not.toBeNull());
    renderHook(() => useAuthenticatedImage("ast_3")).unmount();
    for (const id of ["ast_1", "ast_2", "ast_3"]) renderHook(() => useAuthenticatedImage(id));
    expect([asked("ast_1"), asked("ast_2"), asked("ast_3")]).toEqual([2, 2, 2]);
  });

  it("lets them go on a sign-in and a sign-out, not on a refresh", async () => {
    await showOnce("ast_1");
    setApiKey("tok-refreshed");
    renderHook(() => useAuthenticatedImage("ast_1"));
    expect(asked("ast_1")).toBe(1);
    signedIn("tok-someone");
    const afterSignIn = renderHook(() => useAuthenticatedImage("ast_1"));
    expect(asked("ast_1")).toBe(2);
    act(() => held[held.length - 1].answer(webp()));
    await waitFor(() => expect(afterSignIn.result.current.url).not.toBeNull());
    renderHook(() => useAuthenticatedImage("ast_1"));
    expect(asked("ast_1")).toBe(2);  // kept again for the new person
    clearApiKey();
    setApiKey("tok");
    renderHook(() => useAuthenticatedImage("ast_1"));
    expect(asked("ast_1")).toBe(3);
  });

  it("doesn't keep a download that was on its way when the person changed", async () => {
    const before = renderHook(() => useAuthenticatedImage("ast_1"));
    signedIn("tok-someone");
    act(() => held[0].answer(webp()));
    await waitFor(() => expect(before.result.current.url).not.toBeNull());
    renderHook(() => useAuthenticatedImage("ast_1"));
    expect(asked("ast_1")).toBe(2);
  });
});
