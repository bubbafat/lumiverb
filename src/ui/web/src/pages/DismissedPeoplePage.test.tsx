/** A dismissed group given to someone already named: one request, all or nothing. (Real client; made-up answers.) */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import DismissedPeoplePage from "./DismissedPeoplePage";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const group = { person_id: "per_x", display_name: "(dismissed)", face_count: 3, can_edit: true };
const fetchMock = vi.fn();
let merge: () => Response;
/** What changed something, in order. */
let changes: string[];

beforeEach(() => {
  changes = [];
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
    if (init?.method && init.method !== "GET") {
      changes.push(`${init.method} ${path} ${init.body}`);
      return path === "/people/per_ada/merge" ? merge() : json({ ...group, display_name: "(merging)" });
    }
    if (path === "/me") return json({ email: "a@b.c", role: "editor" });
    if (path === "/people/dismissed") return json({ items: [group], next_cursor: null });
    if (path === "/people/per_x/nearest") return json([{ person_id: "per_ada", display_name: "Ada", face_count: 9 }]);
    return json({ items: [], next_cursor: null });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

async function pickAda() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><DismissedPeoplePage /></MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Restore & Name" }));
  fireEvent.click(await screen.findByRole("button", { name: /^Ada/ }));
}

describe("a dismissed group given to someone named", () => {
  it("is one request", async () => {
    merge = () => json({ person_id: "per_ada", display_name: "Ada", face_count: 12 });
    await pickAda();
    await waitFor(() => expect(changes).toEqual(['POST /people/per_ada/merge {"source_person_id":"per_x"}']));
  });

  it("changes nothing when it fails, and says why", async () => {
    merge = () => json({ error: { code: "internal", message: "The database didn't answer" } }, 500);
    await pickAda();
    expect(await screen.findByText("The database didn't answer")).toBeTruthy();
    expect(changes).toHaveLength(1); // the merge: nobody restored under a stand-in name
  });
});
