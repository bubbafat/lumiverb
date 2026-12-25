/** Pages with files of their own: what happens when one doesn't come. */
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { fetchPages, page } from "./loadPage";

const reload = vi.fn();
const address = window.location;
const fetchMock = vi.fn();
const siteWith = (main: string) =>
  new Response(`<!doctype html><html><head><script type="module" crossorigin src="${main}"></script></head></html>`);
const gone = () => Promise.reject(new TypeError("Failed to fetch dynamically imported module"));

beforeEach(() => {
  document.head.innerHTML = '<script type="module" src="/assets/index-old.js"></script>';
  vi.stubGlobal("fetch", fetchMock);
  Object.assign(globalThis, { location: { ...address, reload } });
});

afterEach(() => {
  cleanup();
  document.head.innerHTML = "";
  vi.unstubAllGlobals();
  Object.assign(globalThis, { location: address });
  vi.resetAllMocks();
  vi.useRealTimers();
});

function show(load: Parameters<typeof page>[0]) {
  const Shown = page(load);
  render(<Suspense fallback="loading"><Shown /></Suspense>);
}

describe("a page's file", () => {
  it("is shown when it comes, with nothing else asked", async () => {
    show(async () => ({ default: () => <p>Trash</p> }));
    expect(await screen.findByText("Trash")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("that went with an update loads the address again, with the new build", async () => {
    fetchMock.mockResolvedValue(siteWith("/assets/index-new.js"));
    show(gone);
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith("/", { cache: "no-store" });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says so when the site is still this build, and Try again loads the address again", async () => {
    fetchMock.mockImplementation(async () => siteWith("/assets/index-old.js"));
    show(gone);
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't reach Lumiverb. Try again");
    expect(reload).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  });

  it("isn't taken for another build's by an extension's script before the app's", async () => {
    document.head.insertAdjacentHTML("afterbegin", '<script type="module" src="chrome-extension://x/y.js"></script>');
    fetchMock.mockImplementation(async () => siteWith("/assets/index-old.js"));
    show(gone);
    await screen.findByRole("alert");
    expect(reload).not.toHaveBeenCalled();
  });

  it.each([
    ["the site doesn't answer", () => Promise.reject(new TypeError("Failed to fetch"))],
    ["the web server's error page answers", () => Promise.resolve(new Response("<h1>502</h1>", { status: 502 }))],
    ["something else answers, as a hotel's sign-in", () => Promise.resolve(new Response("<h1>Welcome, guest</h1>"))],
  ])("that didn't come says so, and keeps the app, when %s", async (_when, answer) => {
    fetchMock.mockImplementation(answer);
    show(gone);
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't reach Lumiverb. Try again");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(reload).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toBeTruthy();
  });
});

describe("fetching every page's file in advance", () => {
  it("does it shortly after, whatever comes of it", async () => {
    vi.useFakeTimers();
    const trash = vi.fn(async () => ({ default: () => null }));
    const people = vi.fn(gone);
    page(trash);
    page(people);
    const stop = fetchPages();
    expect(trash).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(trash).toHaveBeenCalledTimes(1);
    expect(people).toHaveBeenCalledTimes(1);
    stop();
  });

  it("that missed one loads the address again when it's shown: the browser may not ask the site twice", async () => {
    vi.useFakeTimers();
    const People = page(gone);
    fetchPages();
    await vi.advanceTimersByTimeAsync(2_000);
    vi.useRealTimers();
    expect(reload).not.toHaveBeenCalled();
    fetchMock.mockImplementation(async () => siteWith("/assets/index-old.js"));
    render(<Suspense fallback="loading"><People /></Suspense>);
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
