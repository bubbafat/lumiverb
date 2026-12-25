/** What was done to people, and its Undo: on the page that did it, on the next one, and on the list of recent changes.
 * (Real client; made-up answers.) */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import DismissedPeoplePage from "./DismissedPeoplePage";
import PeopleChangesPage from "./PeopleChangesPage";
import PeoplePage from "./PeoplePage";
import PersonDetailPage from "./PersonDetailPage";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const refusal = (code: string, message: string) => json({ error: { code, message } }, 409);
const bob = { person_id: "per_bob", display_name: "Bob", face_count: 4, can_edit: true };
const ada = { person_id: "per_ada", display_name: "Ada", face_count: 9, can_edit: true };
const cluster = {
  cluster_id: "fc_a", size: 5, editable: 5,
  faces: [{ face_id: "face_1", asset_id: "ast_1", bounding_box: null, detection_confidence: 0.9, rel_path: "1.jpg" }],
};
const change = (id: string, action: string, more = {}) => ({
  change_id: id, action, person_id: null, name: null, dismissed: false, into_person_id: null, into_name: null, faces: 3,
  made_at: new Date(Date.now() - 5 * 60_000).toISOString(), ...more,
});

const fetchMock = vi.fn();
let role: string;
/** Their role on the one library, where it isn't their account's. */
let here: string | undefined;
let changes: ReturnType<typeof change>[];
let undone: () => Response;
let clusters: (typeof cluster)[];
/** What changed something, in order. */
let sent: string[];

beforeEach(() => {
  role = "editor";
  here = undefined;
  changes = [];
  sent = [];
  clusters = [cluster];
  undone = () => json({ ...change("pch_1", "merge"), returned: 4, stayed: 0 });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("confirm", () => true);
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
    if (init?.method && init.method !== "GET") {
      sent.push(`${init.method} ${path}`);
      if (path.endsWith("/undo")) return undone();
      if (path === "/people/per_ada/merge") return json({ ...ada, change_id: "pch_1" });
      if (path === "/faces/clusters/fc_a/name") return json({ ...ada, change_id: "pch_1" }, 201);
      return json({ person_id: "per_x", change_id: "pch_1" });
    }
    if (path === "/me") return json({ email: "a@b.c", role });
    if (path === "/libraries") return json([{ library_id: "lib_1", name: "Footage", role: here ?? role }]);
    if (path === "/people") return json({ items: [ada, bob], next_cursor: null });
    if (path === "/people/per_bob") return json(bob);
    if (path === "/people/per_bob/nearest" || path === "/people/per_x/nearest" || path.endsWith("/nearest-people")) {
      return json([{ ...ada, distance: 0.1 }]);
    }
    if (path === "/people/dismissed") return json({ items: [{ ...bob, person_id: "per_x" }], next_cursor: null });
    if (path === "/people/changes") return json({ items: changes, next_cursor: null });
    if (path === "/faces/clusters") {
      return json({ clusters, truncated: false, max_cluster_size: 5, computed_at: null, pending: false });
    }
    return json({ items: [], next_cursor: null });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

function open(at: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="people" element={<PeoplePage />} />
          <Route path="people/changes" element={<PeopleChangesPage />} />
          <Route path="people/dismissed" element={<DismissedPeoplePage />} />
          <Route path="people/:personId" element={<PersonDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** The notice says this; its Undo is clicked, and the undo said. */
async function undoIt(says: string) {
  const notice = await screen.findByRole("status");
  expect(notice.textContent).toContain(says);
  fireEvent.click(within(notice).getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(sent[sent.length - 1]).toBe("POST /people/changes/pch_1/undo"));
  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Undone."));
}

describe("undoing what was just done", () => {
  it("offers a merge's undo on the page it lands on", async () => {
    open("/people/per_bob");
    fireEvent.click(await screen.findByRole("button", { name: "Merge into..." }));
    fireEvent.click(await screen.findByRole("button", { name: /^Ada/ }));
    await screen.findByRole("heading", { name: "People" });
    await undoIt("Merged Bob into Ada.");
    expect(sent).toEqual(["POST /people/per_ada/merge", "POST /people/changes/pch_1/undo"]);
  });

  it("offers a delete's", async () => {
    open("/people/per_bob");
    fireEvent.click(await screen.findByRole("button", { name: "Delete person" }));
    await undoIt("Deleted Bob.");
  });

  it("brings a named group's card back", async () => {
    open("/people");
    fireEvent.click(await screen.findByRole("button", { name: "Name all 5" }));
    fireEvent.change(screen.getByPlaceholderText("Enter name..."), { target: { value: "Ada" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByText("5 clips")).toBeNull(), { timeout: 3000 });
    await undoIt("Named the group Ada.");
    expect(await screen.findByRole("button", { name: "Name all 5" })).toBeTruthy();
  });

  it("offers adding a group to someone, and dismissing one", async () => {
    open("/people");
    fireEvent.click(await screen.findByRole("button", { name: "All 5 are..." }));
    fireEvent.click(await screen.findByRole("button", { name: /^Ada \(9\)/ }));
    await undoIt("Added the group to Ada.");
    fireEvent.click(await screen.findByTitle(/^Dismiss —/));
    await undoIt("Dismissed the group.");
  });

  it("keeps a card undone while it was still on its way out", async () => {
    clusters = [cluster, { ...cluster, cluster_id: "fc_b", size: 3, editable: 3 }];
    open("/people");
    fireEvent.click((await screen.findAllByTitle(/^Dismiss —/))[0]);
    fireEvent.click(within(await screen.findByRole("status")).getByRole("button", { name: "Undo" }));
    await screen.findByText("Undone.");
    await new Promise((r) => setTimeout(r, 900));  // longer than the card takes to go
    expect(screen.getByRole("button", { name: "Name all 5" }).closest(".pointer-events-none")).toBeNull();
  });

  it("offers giving a dismissed group to someone", async () => {
    open("/people/dismissed");
    fireEvent.click(await screen.findByRole("button", { name: "Restore & Name" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Ada/ }));
    await undoIt("Added the group to Ada.");
  });

  it("says why an undo was refused", async () => {
    undone = () => refusal("undo_later_first", "Undo the later change first: Ada merged into Cy.");
    open("/people/per_bob");
    fireEvent.click(await screen.findByRole("button", { name: "Delete person" }));
    fireEvent.click(within(await screen.findByRole("status")).getByRole("button", { name: "Undo" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Couldn't undo: Undo the later change first: Ada merged into Cy.");
  });
});

describe("the recent changes", () => {
  it("lists each in words, with an undo", async () => {
    changes = [
      change("pch_5", "merge", { name: "Bob", into_name: "Ada" }),
      change("pch_4", "merge", { dismissed: true, into_name: "Ada" }),
      change("pch_3", "delete", { name: "Cy", faces: 1 }),
      change("pch_2", "assign", { into_name: "Ada" }),
      change("pch_1", "name", { into_name: "Di" }),
      change("pch_0", "dismiss"),
    ];
    undone = () => json({ ...changes[0], returned: 2, stayed: 1 });
    open("/people/changes");
    const rows = await screen.findAllByRole("listitem");
    expect(rows.map((r) => r.querySelector("p")!.textContent)).toEqual([
      "Bob merged into Ada", "A dismissed group merged into Ada", "Cy deleted", "A group added to Ada",
      "A group named Di", "A group dismissed",
    ]);
    expect(rows[2].textContent).toContain("1 face · 5 minutes ago");
    changes = changes.slice(1);
    fireEvent.click(screen.getByRole("button", { name: "Undo: Bob merged into Ada" }));
    await waitFor(() => expect(screen.getAllByRole("listitem")).toHaveLength(5));
    expect(sent).toEqual(["POST /people/changes/pch_5/undo"]);
    expect(screen.getByRole("status").textContent).toContain("Undone, except 1 face changed since.");
  });

  it("drops one undone somewhere else, saying so", async () => {
    changes = [change("pch_1", "delete", { name: "Cy" })];
    undone = () => refusal("already_undone", "This has already been undone.");
    open("/people/changes");
    fireEvent.click(await screen.findByRole("button", { name: "Undo: Cy deleted" }));
    changes = [];
    expect((await screen.findByRole("alert")).textContent).toContain("already been undone");
    expect(await screen.findByText("Nothing to undo.")).toBeTruthy();
  });

  it("says when there's nothing to undo", async () => {
    open("/people/changes");
    expect(await screen.findByText("Nothing to undo.")).toBeTruthy();
  });

  it("is an editor's: a viewer isn't shown the way there, and asks the server for nothing", async () => {
    role = "viewer";
    open("/people/changes");
    expect(await screen.findByText("Only someone who edits a library can undo changes.")).toBeTruthy();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/people/changes"))).toBe(false);
    cleanup();
    open("/people");
    await screen.findByText("Ada");
    expect(screen.queryByRole("link", { name: "Recent changes" })).toBeNull();
  });

  it("is there for a viewer who edits a library, and not for an editor who edits none", async () => {
    [role, here] = ["viewer", "editor"];
    open("/people/changes");
    expect(await screen.findByText("Nothing to undo.")).toBeTruthy();
    cleanup();
    [role, here] = ["editor", "viewer"];
    open("/people/changes");
    expect(await screen.findByText("Only someone who edits a library can undo changes.")).toBeTruthy();
  });

  it("is linked from People for an editor", async () => {
    open("/people");
    expect((await screen.findByRole("link", { name: "Recent changes" })).getAttribute("href")).toBe("/people/changes");
  });
});
