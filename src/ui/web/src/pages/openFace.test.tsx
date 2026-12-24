/**
 * The open photo in the address (lib/useOpenPhoto) on the People pages, where it's opened from a face: which face it's
 * about, and what tagging it does. With the real viewer and the browser's own history (jsdom's). What every page with a
 * viewer does is in openPhoto.test.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { ApiError } from "../api/client";
import DismissedPeoplePage from "./DismissedPeoplePage";
import PeoplePage from "./PeoplePage";

const api = vi.hoisted(() => ({
  getApiKey: vi.fn(),
  getAsset: vi.fn(),
  getCurrentUser: vi.fn(),
  listLibraries: vi.fn(),
  listPeople: vi.fn(),
  getClusters: vi.fn(),
  listClusterFaces: vi.fn(),
  listFaces: vi.fn(),
  assignFace: vi.fn(),
  getNearestPeopleForFace: vi.fn(),
  listDismissedPeople: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  ...api,
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: (id: string) => ({ url: `blob:${id}`, isLoading: false, error: null }),
}));
vi.mock("../api/useFaceCrop", () => ({ useFaceCrop: () => ({ url: "blob:crop", isLoading: false }) }));
vi.mock("../components/PluginFactsSection", () => ({ PluginFactsSection: () => null }));

/** A face of the group in photo n: another face in the same photo has another letter. */
const face = (n: number, letter = "a") => ({
  face_id: `face_${n}${letter}`, asset_id: `ast_${n}`, rel_path: `trip/${n}.jpg`, media_type: "image", frame_ms: null,
  seen_ms: null, bounding_box: { x: 0.1, y: 0.1, w: 0.2, h: 0.2 }, detection_confidence: 0.9, taken_at: null,
});
const group = (id: string, ...faces: ReturnType<typeof face>[]) => ({ cluster_id: id, size: faces.length, faces, newest: null });
function groups(...clusters: ReturnType<typeof group>[]) {
  api.getClusters.mockResolvedValue({ clusters, truncated: false, max_cluster_size: 9, computed_at: null, pending: false });
}
const ADA = { person_id: "per_ada", display_name: "Ada", face_count: 3, representative_face_id: null,
  representative_asset_id: null, confirmation_count: 0 };

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
  api.getApiKey.mockReturnValue("test-key");
  api.getCurrentUser.mockResolvedValue({ role: "editor" });
  api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Footage", role: "editor" }]);
  api.getAsset.mockImplementation(async (id: string) => ({ asset_id: id, library_id: "lib_1", rel_path: `trip/${id}.jpg`,
    media_type: "image", status: "described", face_count: 1, ai_tags: [], corrected: [], taken_at: null }));
  api.listPeople.mockResolvedValue({ items: [ADA], next_cursor: null });
  api.listFaces.mockImplementation(async (id: string) => ({ faces: ["a", "b"].map((letter) => ({
    face_id: `${id.replace("ast", "face")}${letter}`, bounding_box: { x: 0.1, y: 0.1, w: 0.2, h: 0.2 },
    detection_confidence: 0.9, person: null })) }));
  api.getNearestPeopleForFace.mockResolvedValue([{ person_id: "per_ada", display_name: "Ada", face_count: 3, distance: 0.1 }]);
  groups(group("fc_1", face(1), face(2), face(3)), group("fc_2", face(3, "b"), face(4)));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
async function settle() {
  await wait(20);
  await wait(20);
}

/** The page at this address, reached from another one; its unmount leaves the history as it is (a reload). */
async function visit(at: string) {
  window.history.pushState(null, "", "/start");
  window.history.pushState(null, "", at);
  return load();
}
async function load() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  const page = render(
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <Routes>
          <Route path="/people" element={<PeoplePage />} />
          <Route path="/people/dismissed" element={<DismissedPeoplePage />} />
          <Route path="/start" element={<p>Before Lumiverb</p>} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>,
  );
  await wait(100);
  await wait(100);
  return page;
}

const viewer = () => document.querySelector<HTMLElement>("[data-lightbox]");
const shown = () => viewer() && viewer()!.querySelector("img")!.src.replace("blob:", "");
/** The face the viewer is about, by whose likeness it asks for. */
const about = () => api.getNearestPeopleForFace.mock.lastCall?.[0];
const search = () => window.location.search;
async function travel(by: number) {
  await act(async () => {
    const popped = new Promise((r) => window.addEventListener("popstate", r, { once: true }));
    window.history.go(by);
    await vi.advanceTimersByTimeAsync(10);
    await popped;
  });
  await wait(100);
}
async function openFace(name: string, which = 0) {
  const button = screen.getAllByRole("button", { name })[which];
  fireEvent.click(button);
  await settle();
  await wait(50);
  return button;
}
async function next() {
  fireEvent.keyDown(window, { key: "ArrowRight" });
  await wait(400);
}
async function tagAsAda() {
  await wait(50);  // the box that asks who it is opens by itself
  fireEvent.click(within(viewer()!).getByRole("button", { name: /^Ada/ }));
  await wait(20);
}

describe("a group of faces", () => {
  it("moves on to the next face once one is tagged, though the group goes from the page meanwhile", async () => {
    await visit("/people");
    await openFace("trip/1.jpg");
    expect(shown()).toBe("ast_1");
    // As the server does: a group with a tagged face is left out until they're worked out again.
    groups(group("fc_2", face(3, "b"), face(4)));
    await tagAsAda();
    expect(api.assignFace).toHaveBeenCalledWith("face_1a", { personId: "per_ada" });
    await wait(400);
    expect(shown()).toBe("ast_2");
    await tagAsAda();
    expect(api.assignFace).toHaveBeenLastCalledWith("face_2a", { personId: "per_ada" });
    await wait(400);
    expect(shown()).toBe("ast_3");
    await tagAsAda();  // the last one: back to the page
    await wait(400);
    expect([viewer(), window.location.pathname, search()]).toEqual([null, "/people", ""]);
    // Its group is gone, and the photo is in another one: focus goes to it there.
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "trip/3.jpg" }));
    await travel(-1);
    expect(window.location.pathname).toBe("/start");
  });

  it("opens a face as one Back entry: Back closes it onto its own group, Forward opens it again", async () => {
    await visit("/people");
    const [first] = screen.getAllByRole("button", { name: "trip/3.jpg" });  // the photo is in the second group too
    await openFace("trip/3.jpg");
    expect([shown(), search(), about()]).toEqual(["ast_3", "?asset=ast_3", "face_3a"]);
    await travel(-1);
    expect([viewer(), search(), window.location.pathname]).toEqual([null, "", "/people"]);
    expect(document.activeElement).toBe(first);
    api.getNearestPeopleForFace.mockClear();
    await travel(1);
    expect(shown()).toBe("ast_3");
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    await wait(400);
    expect([shown(), about()]).toEqual(["ast_2", "face_2a"]);
  });

  it("goes through two faces in one photo, and on", async () => {
    groups(group("fc_1", face(1), face(1, "b"), face(2)));
    await visit("/people");
    await openFace("trip/1.jpg");
    expect([shown(), about()]).toEqual(["ast_1", "face_1a"]);
    await next();
    expect([shown(), about()]).toEqual(["ast_1", "face_1b"]);
    await next();
    expect([shown(), about(), search()]).toEqual(["ast_2", "face_2a", "?asset=ast_2"]);
    expect(within(viewer()!).queryByRole("button", { name: "Next" })).toBeNull();
  });

  it("asks who it is only for the face it's on, of two in one photo", async () => {
    groups(group("fc_1", face(1), face(1, "b"), face(2)));
    await visit("/people");
    await openFace("trip/1.jpg");
    const answer = await api.listFaces("ast_1");
    api.listFaces.mockResolvedValue({ faces: [{ ...answer.faces[0], person: { person_id: "per_ada", display_name: "Ada", dismissed: false } },
      answer.faces[1]] });
    await tagAsAda();
    await wait(400);
    expect([about(), within(viewer()!).queryByText("Who is this?") !== null]).toEqual(["face_1b", true]);
    fireEvent.keyDown(window, { key: "ArrowLeft" });  // back to the one just named
    await wait(400);
    expect([shown(), within(viewer()!).queryByText("Who is this?")]).toEqual(["ast_1", null]);
    await next();
    expect([about(), within(viewer()!).queryByText("Who is this?") !== null]).toEqual(["face_1b", true]);
  });

  it("moves on through a group shown whole, whose list the server keeps as it was", async () => {
    groups({ ...group("fc_1", face(1)), size: 3 });
    api.listClusterFaces.mockResolvedValue({ items: [face(1), face(2), face(3)], next_cursor: null });
    await visit("/people");
    fireEvent.click(screen.getAllByRole("button", { name: /click to see all/ })[0]);
    await settle();
    await openFace("trip/1.jpg");
    groups(group("fc_2", face(3, "b"), face(4)));
    for (const [tagged, then] of [["face_1a", "ast_2"], ["face_2a", "ast_3"]]) {
      await tagAsAda();
      expect(api.assignFace).toHaveBeenLastCalledWith(tagged, { personId: "per_ada" });
      await wait(400);
      expect(shown()).toBe(then);
    }
    expect(api.listClusterFaces.mock.calls.length).toBeGreaterThan(1);  // asked again after a tag
  });

  it("shows the photo on its own after a reload, and closes back to the page", async () => {
    const page = await visit("/people");
    await openFace("trip/1.jpg");
    page.unmount();
    await load();
    expect(shown()).toBe("ast_1");
    expect(within(viewer()!).queryByRole("button", { name: "Next" })).toBeNull();
    fireEvent.click(within(viewer()!).getByRole("button", { name: "Close" }));
    await settle();
    expect([viewer(), window.location.pathname, search()]).toEqual([null, "/people", ""]);
  });
});

describe("someone who can't name the face", () => {
  const asks = () => within(viewer()!).queryByText("Who is this?") !== null;

  it("isn't asked who it is, in a group or among the dismissed", async () => {
    api.getCurrentUser.mockResolvedValue({ role: "viewer" });
    api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Footage", role: "viewer" }]);
    api.listDismissedPeople.mockResolvedValue({ items: [{ person_id: "per_x", display_name: "", face_count: 1,
      representative_face_id: "face_5a", representative_asset_id: "ast_5", confirmation_count: 0 }], next_cursor: null });
    const page = await visit("/people");
    expect(screen.queryByText(/Click a face to tag it/)).toBeNull();
    await openFace("trip/1.jpg");
    expect([shown(), asks()]).toEqual(["ast_1", false]);
    await next();
    expect([shown(), asks()]).toEqual(["ast_2", false]);
    page.unmount();
    await visit("/people/dismissed");
    fireEvent.click(document.querySelector('[data-asset-id="ast_5"]')!);
    await settle();
    await wait(50);
    expect([shown(), asks()]).toEqual(["ast_5", false]);
    expect(api.getNearestPeopleForFace).not.toHaveBeenCalled();
  });

  it("goes by the photo's own library, not the account", async () => {
    api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Footage", role: "editor" },
      { library_id: "lib_2", name: "Family", role: "viewer" }]);
    const clip = api.getAsset.getMockImplementation()!;
    api.getAsset.mockImplementation(async (id: string) => ({ ...(await clip(id)), library_id: id === "ast_2" ? "lib_2" : "lib_1" }));
    await visit("/people");
    screen.getAllByText(/Click a face to tag it/);
    await openFace("trip/1.jpg");
    expect([shown(), asks()]).toEqual(["ast_1", true]);
    await next();
    expect([shown(), asks()]).toEqual(["ast_2", false]);
    await next();
    expect([shown(), asks()]).toEqual(["ast_3", true]);
  });
});

it.each(["/people", "/people/dismissed"])("%s says a linked photo isn't available", async (at) => {
  api.listDismissedPeople.mockResolvedValue({ items: [], next_cursor: null });
  api.getAsset.mockRejectedValue(new ApiError(404, "Asset not found"));
  await visit(`${at}?asset=ast_gone`);
  expect(screen.getByRole("alert").textContent).toContain("That photo isn't available.");
  expect([viewer(), window.location.pathname, search()]).toEqual([null, at, ""]);
});

describe("dismissed people", () => {
  it("opens the photo about the one picked, and Back closes it", async () => {
    const dismissed = (letter: string) => ({ person_id: `per_${letter}`, display_name: "", face_count: 1,
      representative_face_id: `face_5${letter}`, representative_asset_id: "ast_5", confirmation_count: 0 });
    api.listDismissedPeople.mockResolvedValue({ items: [dismissed("a"), dismissed("b")], next_cursor: null });
    await visit("/people/dismissed");
    const tiles = document.querySelectorAll<HTMLElement>('[data-asset-id="ast_5"]');
    for (const [i, letter] of ["a", "b"].entries()) {
      fireEvent.click(tiles[i]);
      await settle();
      await wait(50);
      expect([shown(), search(), about()]).toEqual(["ast_5", "?asset=ast_5", `face_5${letter}`]);
      await travel(-1);
      expect([viewer(), window.location.pathname]).toEqual([null, "/people/dismissed"]);
    }
  });
});
