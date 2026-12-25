/** Pages with files of their own: what happens when one doesn't come. */
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { fetchPages, page } from "./loadPage";

const reload = vi.fn();
const fetchMock = vi.fn();
const siteWith = (main: string) =>
  new Response(`<!doctype html><html><head><script type="module" crossorigin src="${main}"></script></head></html>`);
const gone = () => Promise.reject(new TypeError("Failed to fetch dynamically imported module"));

beforeEach(() => {
  document.head.innerHTML = '<script type="module" src="/assets/index-old.js"></script>';
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("location", { ...window.location, reload });
});

afterEach(() => {
  cleanup();
  document.head.innerHTML = "";
  vi.unstubAllGlobals();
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

  it.each([
    ["the site is still this build", () => Promise.resolve(siteWith("/assets/index-old.js"))],
    ["the site doesn't answer", () => Promise.reject(new TypeError("Failed to fetch"))],
    ["the web server's error page answers", () => Promise.resolve(new Response("<h1>502</h1>", { status: 502 }))],
    ["something else answers, as a hotel's sign-in", () => Promise.resolve(new Response("<h1>Welcome, guest</h1>"))],
  ])("that didn't come says so, and doesn't load again by itself, when %s", async (_when, answer) => {
    fetchMock.mockImplementation(answer);
    show(gone);
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't reach Lumiverb. Try again");
    expect(reload).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

it("fetches every page's file shortly after, whatever comes of it", async () => {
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
