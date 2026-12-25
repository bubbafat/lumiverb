/** The app itself on a public library's link: a visitor gets the library alone, and asks for nothing they'd be
 * refused. (Someone signed in: main.signedIn.test.tsx. The app is put together once in each.) */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";

const asked: string[] = [];
const library = { library_id: "lib_1", name: "Holiday", root_path: null, is_public: true };
const ANSWERS: [RegExp, unknown][] = [
  [/^\/v1\/libraries\/lib_1$/, library],
  [/^\/v1\/libraries\/lib_1\/revision$/, { library_id: "lib_1", revision: 1, asset_count: 0 }],
  [/^\/v1\/query$/, { items: [], next_cursor: null }],
];

beforeEach(() => {
  asked.length = 0;
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const { pathname } = new URL(url, "http://x");
    asked.push(pathname);
    const answer = ANSWERS.find(([path]) => path.test(pathname));
    return new Response(JSON.stringify(answer ? answer[1] : {}), { status: answer ? 200 : 404 });
  }));
  document.body.innerHTML = '<div id="root"></div>';
  window.history.replaceState({}, "", "/libraries/lib_1/browse?f=media:video");
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
  window.history.replaceState({}, "", "/");
});

it("shows a visitor the library, and signing in that comes back to it", async () => {
  await import("./main");
  expect(await screen.findByRole("heading", { name: "Holiday" })).toBeTruthy();
  await screen.findByText("Nothing matches your filters");
  expect(screen.getAllByRole("link").map((a) => a.textContent)).toEqual(["Sign in"]);
  expect(screen.getByRole("link", { name: "Sign in" }).getAttribute("href"))
    .toBe(`/login?next=${encodeURIComponent("/libraries/lib_1/browse?f=media:video")}`);
  expect([...new Set(asked)].sort()).toEqual([
    "/v1/assets/facets", "/v1/libraries/lib_1", "/v1/libraries/lib_1/directories", "/v1/libraries/lib_1/revision",
    "/v1/query",
  ]);
});
