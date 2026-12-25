/** The app itself for someone signed in: a library's page is inside the app, whose own files come after the first. */
import { afterEach, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { setApiKey } from "./api/client";

const library = { library_id: "lib_1", name: "Holiday", root_path: null, is_public: true };
const ANSWERS: Record<string, unknown> = {
  "/v1/libraries": [library],
  "/v1/libraries/lib_1": library,
  "/v1/me": { user_id: "u1", email: "a@b.c", role: "viewer" },
  "/v1/query": { items: [], next_cursor: null },
};

afterEach(() => {
  window.localStorage.clear();
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
  window.history.replaceState({}, "", "/");
});

it("shows a public library's page inside the app", async () => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const answer = ANSWERS[new URL(url, "http://x").pathname];
    return new Response(JSON.stringify(answer ?? {}), { status: answer ? 200 : 404 });
  }));
  document.body.innerHTML = '<div id="root"></div>';
  window.history.replaceState({}, "", "/libraries/lib_1/browse");
  setApiKey("token");
  await import("./main");
  expect((await screen.findAllByRole("link", { name: "People" }, { timeout: 4_000 })).length).toBeGreaterThan(0);
  expect(screen.queryByRole("link", { name: "Sign in" })).toBeNull();
});
