/**
 * The open photo in the address (lib/useOpenPhoto), on each page with a viewer: what Back, ×, a link, a reload and each
 * click in the viewer do. With the real viewer and the browser's own history (jsdom's), since who closes what, and
 * how many times, is the point.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import { ApiError } from "../api/client";
import BrowsePage from "./BrowsePage";
import PersonDetailPage from "./PersonDetailPage";
import ProjectDetailPage from "./ProjectDetailPage";
import PublicProjectPage from "./PublicProjectPage";
import AllPhotosPage from "./AllPhotosPage";
import { stubLayout } from "./scrolledGrid.testutil";

const api = vi.hoisted(() => ({
  getApiKey: vi.fn(),
  getAsset: vi.fn(),
  getLibrary: vi.fn(),
  getLibraryRevision: vi.fn(),
  listLibraries: vi.fn(),
  listDirectories: vi.fn(),
  queryAssets: vi.fn(),
  getFilteredFacets: vi.fn(),
  lookupRatings: vi.fn(),
  getCurrentUser: vi.fn(),
  getTenantSettings: vi.fn(),
  listProjects: vi.fn(),
  listFaces: vi.fn(),
  findSimilar: vi.fn(),
  archiveClips: vi.fn(),
  trashClips: vi.fn(),
  createSavedView: vi.fn(),
  getProject: vi.fn(),
  listProjectAssets: vi.fn(),
  getPerson: vi.fn(),
  listPersonFaces: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  ...api,
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: (id: string) => ({ url: `blob:${id}`, isLoading: false, error: null }),
}));
vi.mock("../components/PluginFactsSection", () => ({ PluginFactsSection: () => null }));

const ALL = "/browse";
const LIBRARY = "/libraries/lib_1/browse";
const PROJECT = "/projects/prj_1";
const PUBLIC_PROJECT = "/public/projects/prj_1";
const PERSON = "/people/per_grace";

function clip(name: string) {
  return {
    asset_id: `ast_${name}`, library_id: "lib_1", library_name: "Footage", rel_path: `trip/${name}.jpg`,
    file_size: 1000, media_type: "image", width: 1600, height: 1200, taken_at: "2026-04-09T12:00:00Z",
    status: "described", duration_sec: null, camera_make: null, camera_model: null, iso: null, aperture: null,
    focal_length: null, focal_length_35mm: null, lens_model: null, flash_fired: null, gps_lat: null, gps_lon: null,
    face_count: 1, created_at: null, search_context: null,
  };
}
const details = (id: string) => ({
  ...clip(id.replace("ast_", "")), proxy_key: null, thumbnail_key: null, video_preview_key: null, ai_tags: ["boat"],
  ai_description: null, camera_make: "Sony", camera_model: "A7", lens_model: "FE 35mm", focal_length: 35,
  focal_length_35mm: null, iso: 200, aperture: 2.8, exposure_time_us: 4000, corrected: [], video_facet: null, note: null,
});
const listing = (...names: string[]) => ({ items: names.map(clip), next_cursor: null, total_estimate: names.length, best: null });

const PROJECT_DETAILS = { project_id: "prj_1", name: "Boats", description: null, cover_asset_id: null, owner_user_id: "usr_1",
  visibility: "public", ownership: "own", sort_order: "manual", asset_count: 5, created_at: null, updated_at: null, status: "active" };

/** What the page's list holds: a search's answer, a person's, or a project's clips (the public page asks for them itself). */
function holds(...names: string[]) {
  api.queryAssets.mockImplementation(async () => listing(...names));
  const inProject = { items: names.map(clip), next_cursor: null, sort_order: "manual" };
  api.listProjectAssets.mockResolvedValue(inProject);
  api.listPersonFaces.mockResolvedValue({ next_cursor: null, items: names.map((name) => ({
    face_id: `f_${name}`, asset_id: `ast_${name}`, rel_path: `trip/${name}.jpg`, media_type: "image", frame_ms: null, seen_ms: null,
    bounding_box: null, detection_confidence: 0.9, taken_at: null })) });
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    new Response(JSON.stringify(url.includes("/assets") ? inProject : PROJECT_DETAILS))));
}

/** One photo's file was changed or replaced: the server names the photo at its path now. */
function replaced(id: string, by: string) {
  api.getAsset.mockImplementation(async (asked: string) => {
    if (asked === id) throw new ApiError(404, "Another file is at this clip's path now", "replaced", { asset_id: by });
    return details(asked);
  });
}

class FakeResizeObserver {
  constructor(private cb: ResizeObserverCallback) {}
  observe(target: Element) {
    this.cb([{ target, contentRect: { width: 1200, height: 800 } } as unknown as ResizeObserverEntry],
            this as unknown as ResizeObserver);
  }
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
  // The public project's page scrolls in an element of its own.
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1200);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(800);
  localStorage.clear();
  api.getApiKey.mockReturnValue("test-key");
  api.getAsset.mockImplementation(async (id: string) => details(id));
  api.getLibrary.mockResolvedValue({ library_id: "lib_1", name: "Footage", root_path: "/m", is_public: false });
  api.getLibraryRevision.mockResolvedValue({ library_id: "lib_1", revision: 1, asset_count: 5 });
  api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Footage", root_path: "/m", revision: 1,
                                         last_scan_at: null, status: "active", is_public: false, role: "editor" }]);
  api.listDirectories.mockResolvedValue([]);
  api.getFilteredFacets.mockResolvedValue({ media_types: ["image"], camera_makes: [], camera_models: [],
    lens_models: [], iso_range: [null, null], aperture_range: [null, null], focal_length_range: [null, null],
    has_gps_count: 0, has_face_count: 0 });
  api.lookupRatings.mockResolvedValue({ ratings: {} });
  api.getCurrentUser.mockResolvedValue({ role: "editor" });
  api.getTenantSettings.mockResolvedValue({});
  api.listProjects.mockResolvedValue([]);
  api.listFaces.mockResolvedValue({ faces: [{ face_id: "f_1", bounding_box: { x: 0.1, y: 0.1, w: 0.2, h: 0.2 },
    detection_confidence: 0.9, person: { person_id: "per_ada", display_name: "Ada", dismissed: false } }] });
  api.findSimilar.mockResolvedValue({ embedding_available: true,
    hits: [{ asset_id: "ast_like", rel_path: "trip/like.jpg", distance: 0.1, media_type: "image" }] });
  api.archiveClips.mockResolvedValue({ archived: ["ast_1"] });
  api.trashClips.mockResolvedValue({ trashed: ["ast_1"] });
  api.createSavedView.mockResolvedValue({});
  api.getProject.mockResolvedValue(PROJECT_DETAILS);
  api.getPerson.mockResolvedValue({ person_id: "per_grace", display_name: "Grace", face_count: 5 });
  holds("1", "2", "3", "4", "5");
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

let entries = 0;
/** Back entries added since the page was opened. */
const added = () => window.history.length - entries;

/** The page at this address, reached from another one; its unmount leaves the history as it is (a reload). */
async function visit(at: string) {
  window.history.pushState(null, "", "/start");
  window.history.pushState(null, "", at);
  entries = window.history.length;
  return load();
}
async function load() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  const scroller = document.createElement("div");
  stubLayout(scroller);
  const page = render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={scroller}>
        <BrowserRouter>
          <Routes>
            <Route path="/browse" element={<AllPhotosPage />} />
            <Route path="/libraries/:libraryId/browse" element={<BrowsePage />} />
            <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
            <Route path="/public/projects/:projectId" element={<PublicProjectPage />} />
            <Route path="/people/per_ada" element={<p>Ada's page</p>} />
            <Route path="/people/:personId" element={<PersonDetailPage />} />
            <Route path="/start" element={<p>Before Lumiverb</p>} />
            <Route path="/login" element={<p>Sign in</p>} />
          </Routes>
        </BrowserRouter>
      </ScrollContainerContext.Provider>
    </QueryClientProvider>,
  );
  await wait(100);
  await wait(100);
  return page;
}

async function travel(by: number) {
  await act(async () => {
    const popped = new Promise((r) => window.addEventListener("popstate", r, { once: true }));
    window.history.go(by);
    await vi.advanceTimersByTimeAsync(10);
    await popped;
  });
  await wait(10);
}
const back = () => travel(-1);

/** For what takes a moment and a render: an answer from the server, or a click that goes Back itself. */
async function settle() {
  await wait(20);
  await wait(20);
}

const search = () => decodeURIComponent(window.location.search);
const viewer = () => document.querySelector<HTMLElement>("[data-lightbox]");
/** The photo in the viewer, by its picture: a public page doesn't say its file's name. */
const shown = () => viewer() && viewer()!.querySelector("img")!.src.replace("blob:ast_", "") + ".jpg";
const tile = (name: string) => document.querySelector<HTMLElement>(`[data-asset-id="ast_${name}"]`)!;
const key = (k: string) => fireEvent.keyDown(window, { key: k });
async function openTile(name: string) {
  fireEvent.click(tile(name));
  await settle();  // its details come
}
async function press(name: string | RegExp) {
  fireEvent.click(within(viewer()!).getByRole("button", { name }));
  await wait(10);
}

const BROWSE_PAGES = [["every library's page", ALL], ["a library's page", LIBRARY]];
const EVERY_PAGE = [...BROWSE_PAGES, ["a project's page", PROJECT], ["a public project's page", PUBLIC_PROJECT],
  ["a person's page", PERSON]];

describe.each(EVERY_PAGE)("%s", (_, at) => {
  it("opens a photo as one Back entry: Back closes it, Forward opens it again", async () => {
    await visit(at);
    await openTile("2");
    expect([shown(), search(), added()]).toEqual(["2.jpg", "?asset=ast_2", 1]);
    await back();
    expect([viewer(), search(), window.location.pathname]).toEqual([null, "", at]);
    await travel(1);
    expect(shown()).toBe("2.jpg");
  });

  it("closes with one Back however many photos were stepped through, and focus goes to the last one's tile", async () => {
    await visit(at);
    await openTile("1");
    for (const name of ["2.jpg", "3.jpg", "4.jpg"]) {
      key("ArrowRight");
      await wait(1);
      expect(shown()).toBe(name);
    }
    await wait(1000);
    expect([search(), added()]).toEqual(["?asset=ast_4", 1]);
    await back();
    expect(viewer()).toBeNull();
    expect(document.activeElement).toBe(tile("4"));
  });

  it.each([
    ["×", () => fireEvent.click(within(viewer()!).getByRole("button", { name: "Close" }))],
    ["Escape", () => key("Escape")],
  ])(
    "goes back once with %s, however often it's asked", async (_way, close) => {
      await visit(at);
      await openTile("2");
      const x = within(viewer()!).getByRole("button", { name: "Close" });
      const go = vi.spyOn(window.history, "go");  // jsdom makes one Back of two asked for at once, a browser two
      close();
      fireEvent.click(x);
      key("Escape");
      await settle();
      expect(go.mock.calls).toEqual([[-1]]);
      expect([viewer(), window.location.pathname, search()]).toEqual([null, at, ""]);
      await travel(1);
      expect(shown()).toBe("2.jpg");
    });

  it("goes back with × after stepping too", async () => {
    await visit(at);
    await openTile("1");
    key("ArrowRight");
    await wait(400);
    await press("Close");
    await settle();
    expect([viewer(), search()]).toEqual([null, ""]);
    await travel(1);
    expect(shown()).toBe("2.jpg");
  });

  it("closes a photo opened by its link without leaving the page", async () => {
    await visit(`${at}?asset=ast_2`);
    expect(shown()).toBe("2.jpg");
    await press("Next");
    await wait(400);
    expect(search()).toBe("?asset=ast_3");
    key("Escape");
    await settle();
    expect([viewer(), window.location.pathname, search(), added()]).toEqual([null, at, "", 0]);
  });

  it("still goes back with × after a reload", async () => {
    const page = await visit(at);
    await openTile("2");
    page.unmount();
    await load();
    expect(shown()).toBe("2.jpg");
    await press("Close");
    await settle();
    expect([viewer(), search()]).toEqual([null, ""]);
    await travel(1);
    expect(shown()).toBe("2.jpg");
  });

  it("shows a linked photo that isn't loaded on its own, asking for it once", async () => {
    await visit(`${at}?asset=ast_far`);
    expect(shown()).toBe("far.jpg");
    expect(within(viewer()!).queryByRole("button", { name: "Next" })).toBeNull();
    expect(within(viewer()!).queryByRole("button", { name: "Previous" })).toBeNull();
    key("ArrowRight");
    key(" ");  // a slideshow has nowhere to go
    await wait(5000);
    expect(shown()).toBe("far.jpg");
    expect(api.getAsset.mock.calls.filter(([id]) => id !== "ast_far")).toEqual([]);
    expect(api.getAsset).toHaveBeenCalledTimes(1);
  });

  it.each([403, 404])("says a linked photo isn't available when the server answers %i", async (status) => {
    api.getAsset.mockRejectedValue(new ApiError(status, "Asset not found"));
    await visit(`${at}?f=media:image&asset=ast_far`);
    expect(screen.getByRole("alert").textContent).toContain("That photo isn't available.");
    expect([viewer(), search(), added()]).toEqual([null, "?f=media:image", 0]);
    expect(api.getAsset).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(document.body);  // nothing was closed, so the focus stays where it was
  });

  it("goes on to what's at a linked photo's path now, when its file was changed or replaced", async () => {
    replaced("ast_old", "ast_new");
    await visit(`${at}?f=media:image&asset=ast_old`);
    await settle();
    expect(shown()).toBe("new.jpg");
    expect([search(), added()]).toEqual(["?f=media:image&asset=ast_new", 0]);
    expect(screen.queryByRole("alert")).toBeNull();
    await press("Close");
    await settle();
    expect([viewer(), search()]).toEqual([null, "?f=media:image"]);
  });

  it("goes on to the new photo when the open one's file is changed", async () => {
    await visit(at);
    await openTile("2");
    replaced("ast_2", "ast_new");
    await wait(10_100);
    await settle();
    expect(shown()).toBe("new.jpg");
    expect(screen.queryByRole("alert")).toBeNull();
    await back();
    expect([viewer(), search()]).toEqual([null, ""]);
  });

  it("keeps a linked photo's address when the server can't be reached, and says so", async () => {
    api.getAsset.mockRejectedValue(new ApiError(503, "Service unavailable"));
    await visit(`${at}?asset=ast_far`);
    await wait(2000);
    expect(screen.getByRole("alert").textContent).toContain("Couldn't open the photo: Service unavailable");
    expect([viewer(), search()]).toEqual([null, "?asset=ast_far"]);
    expect(api.getAsset).toHaveBeenCalledTimes(2);
  });

  it("closes a photo that's gone while it's open", async () => {
    await visit(at);
    await openTile("2");
    api.getAsset.mockRejectedValue(new ApiError(404, "Asset not found"));
    await wait(10_100);
    expect(screen.getByRole("alert").textContent).toContain("That photo isn't available.");
    await settle();
    expect([viewer(), search()]).toEqual([null, ""]);
    await back();
    expect(window.location.pathname).toBe("/start");
  });

  it("writes the address a few times a second at most while an arrow key is held, ending on the photo shown", async () => {
    holds(...Array.from({ length: 200 }, (_n, i) => String(i + 1)));
    await visit(at);
    await openTile("1");
    const writes = vi.spyOn(window.history, "replaceState");
    for (let i = 0; i < 60; i++) {
      key("ArrowRight");
      await wait(33);
    }
    await wait(400);
    expect(writes.mock.calls.length).toBeLessThanOrEqual(8);
    expect([shown(), search(), added()]).toEqual(["61.jpg", "?asset=ast_61", 1]);
  });

  it("stays closed when Back comes right after stepping", async () => {
    await visit(at);
    await openTile("1");
    key("ArrowRight");
    await wait(10);
    key("ArrowRight");  // this one's address still waits
    await back();
    expect(viewer()).toBeNull();
    await wait(1000);
    expect([viewer(), search()]).toEqual([null, ""]);
  });
});

describe.each(BROWSE_PAGES)("%s, which can be narrowed and changed", (_, at) => {
  it("keeps showing a photo that a refresh takes out of the grid", async () => {
    await visit(at);
    await openTile("2");
    api.queryAssets.mockImplementation(async () => listing("1", "3"));
    api.getLibraryRevision.mockResolvedValue({ library_id: "lib_1", revision: 2, asset_count: 2 });
    api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Footage", revision: 2, role: "editor" }]);
    for (let s = 0; s < 45; s++) await wait(1000);
    expect(tile("2")).toBeNull();
    expect(shown()).toBe("2.jpg");
    key("ArrowRight");
    await wait(10);
    expect(shown()).toBe("2.jpg");
    await press("Close");
    await settle();
    // Its tile is gone: the grid itself takes the focus.
    expect(document.activeElement?.contains(tile("1"))).toBe(true);
    expect(document.activeElement).not.toBe(document.body);
  });

  it("puts a click that narrows the page in the photo's own entry", async () => {
    await visit(at);
    await openTile("2");
    await press("Sony A7");  // two filters
    await settle();
    expect([viewer(), search(), added()]).toEqual([null, "?f=camera_make:Sony&f=camera_model:A7", 1]);
    await back();
    expect([viewer(), search(), window.location.pathname]).toEqual([null, "", at]);
  });

  it.each([
    ["a tag", "boat", "?f=tag:boat"], ["the date", /2026/, "?f=date:2026-04-09,2026-04-09"],
    ["the lens", "FE 35mm", "?f=lens:FE+35mm"], ["the focal length", /^35mm/, "?f=focal_length:35"],
    ["the ISO", "ISO 200", "?f=iso:200"], ["the aperture", "f/2.8", "?f=aperture:2.8"],
    ["the shutter speed", "1/250", "?f=exposure:4000"],
    ["all exposure settings", "▸", "?f=exposure:4000&f=iso:200&f=aperture:2.8"],
  ])(
    "does the same for %s", async (_what, name, then) => {
      await visit(at);
      await openTile("2");
      await press(name);
      await settle();
      expect([viewer(), search(), added()]).toEqual([null, then, 1]);
    });

  it.each([["Archive", api.archiveClips], ["Move to trash", api.trashClips]])(
    "leaves nothing extra to go Back through after %s", async (button, sent) => {
      await visit(at);
      for (const name of ["1", "2"]) {
        await openTile(name);
        await press(button);
        await settle();
        expect([viewer(), window.location.pathname, search()]).toEqual([null, at, ""]);
      }
      expect(sent).toHaveBeenCalledTimes(2);
      await back();
      expect(window.location.pathname).toBe("/start");
    });

  it("goes to a person in the photo's place, and from a link keeps the link to come back to", async () => {
    await visit(at);
    await openTile("2");
    await press("Show faces");
    await wait(50);
    fireEvent.click(within(viewer()!).getByText("Ada"));
    await wait(10);
    fireEvent.click(within(viewer()!).getByRole("button", { name: "View person" }));
    await wait(10);
    expect(screen.getByText("Ada's page")).toBeTruthy();
    await back();
    expect([viewer(), window.location.pathname, search()]).toEqual([null, at, ""]);
    cleanup();

    await visit(`${at}?asset=ast_2`);  // faces are still shown
    fireEvent.click(within(viewer()!).getByText("Ada"));
    await wait(10);
    fireEvent.click(within(viewer()!).getByRole("button", { name: "View person" }));
    await wait(10);
    expect(screen.getByText("Ada's page")).toBeTruthy();
    await back();
    await wait(100);
    expect(shown()).toBe("2.jpg");
  });

  it("keeps what's selected while a photo opens and closes", async () => {
    await visit(at);
    await openTile("2");
    await back();
    fireEvent.click(within(tile("1")).getByRole("checkbox"));
    await wait(10);
    expect(screen.getByText("1 selected")).toBeTruthy();
    await travel(1);
    expect(shown()).toBe("2.jpg");
    await back();
    expect(screen.getByText("1 selected")).toBeTruthy();
  });
});

describe("a search's best matches", () => {
  it("steps through them, and focus goes back to the match, not to the same photo among the days", async () => {
    api.queryAssets.mockImplementation(async (_f: unknown, opts?: { best?: number }) => ({
      ...listing("1", "2", "3"), best: opts?.best ? { items: [clip("3"), clip("1")], total: 2 } : null,
    }));
    await visit(`${ALL}?f=query:boat`);
    const [match, day] = document.querySelectorAll('[data-asset-id="ast_1"]');
    expect(day).toBeTruthy();
    fireEvent.click(document.querySelector('[data-asset-id="ast_3"]')!);
    await wait(10);
    key("ArrowRight");
    await wait(400);
    expect(search()).toBe("?f=query:boat&asset=ast_1");
    await back();
    expect(document.activeElement).toBe(match);
  });
});

describe("a saved search", () => {
  it("leaves out the open photo", async () => {
    api.getAsset.mockRejectedValue(new ApiError(503, "Service unavailable"));
    await visit(`${ALL}?f=media:image&asset=ast_far`);  // its address stays, for a reload
    fireEvent.click(screen.getByRole("button", { name: "Save search" }));
    fireEvent.change(within(screen.getByRole("dialog")).getByRole("textbox"), { target: { value: "Photos" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save" }));
    await wait(10);
    expect(api.createSavedView).toHaveBeenCalledWith("Photos", "f=media%3Aimage");
  });

  it("on a library's page keeps the library and folder too, and is offered for either", async () => {
    await visit(LIBRARY);
    expect(screen.queryByRole("button", { name: "Save search" })).toBeNull();  // the whole library is in the sidebar
    cleanup();
    await visit(`${LIBRARY}?path=Trips&f=media:image`);
    fireEvent.click(screen.getByRole("button", { name: "Save search" }));
    fireEvent.change(within(screen.getByRole("dialog")).getByRole("textbox"), { target: { value: "Trips" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save" }));
    await wait(10);
    expect(api.createSavedView).toHaveBeenLastCalledWith("Trips", "f=library%3Alib_1&f=path%3ATrips&f=media%3Aimage");
    cleanup();
    await visit(`${LIBRARY}?path=Trips`);
    expect(screen.getByRole("button", { name: "Save search" })).toBeTruthy();
  });

  it("isn't offered on a library's page to someone trying the demo", async () => {
    api.getCurrentUser.mockResolvedValue({ role: "viewer", demo: true });
    await visit(`${LIBRARY}?f=media:image`);
    expect(screen.queryByRole("button", { name: "Save search" })).toBeNull();
  });
});

describe.each([["a library's page", LIBRARY], ["a project's page", PROJECT]])("%s", (_, at) => {
  it("opens a similar photo in the same entry", async () => {
    await visit(at);
    await openTile("2");
    await press("Find similar");
    await wait(50);
    fireEvent.click(within(viewer()!).getByAltText("like.jpg").closest("button")!);
    await wait(400);
    expect([shown(), search(), added()]).toEqual(["like.jpg", "?asset=ast_like", 1]);
    await back();
    // Not in the grid: focus goes to the one first opened.
    expect([viewer(), document.activeElement]).toEqual([null, tile("2")]);
  });
});

describe("a person's page", () => {
  it("is what View person goes to from a photo open on it, with nothing extra to go Back through", async () => {
    api.listFaces.mockResolvedValue({ faces: [{ face_id: "f_2", bounding_box: { x: 0.1, y: 0.1, w: 0.2, h: 0.2 },
      detection_confidence: 0.9, person: { person_id: "per_grace", display_name: "Grace", dismissed: false } }] });
    await visit(PERSON);
    await openTile("2");
    await press("Show faces");
    await wait(50);
    fireEvent.click(within(viewer()!).getByText("Grace"));
    await wait(10);
    await press("View person");
    await settle();
    expect([viewer(), window.location.pathname, search()]).toEqual([null, PERSON, ""]);
    await back();
    expect(window.location.pathname).toBe("/start");
  });
});

describe("a public project's page", () => {
  it("asks for a visitor's linked photo through the project, once the project is there", async () => {
    let answer!: () => void;
    const there = new Promise<void>((r) => { answer = r; });
    const rest = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (url, init) => {
      if (!String(url).includes("/assets")) await there;
      return rest(url, init);
    });
    await visit(`${PUBLIC_PROJECT}?asset=ast_far`);
    expect(api.getAsset).not.toHaveBeenCalled();  // the visit is counted by the project's own request, so that's first
    answer();
    await wait(50);
    await wait(50);
    expect(shown()).toBe("far.jpg");
    expect(api.getAsset.mock.calls).toEqual([["ast_far", undefined, "prj_1"]]);
  });
});

describe("a library's page", () => {
  it("goes to a folder in the photo's place", async () => {
    await visit(LIBRARY);
    await openTile("2");
    await press("trip");
    await settle();
    expect([viewer(), search(), added()]).toEqual([null, "?path=trip", 1]);
  });

  it("asks for a visitor's linked photo as a visitor, once the library says it's public", async () => {
    api.getApiKey.mockReturnValue(null);
    let answer!: (v: object) => void;
    api.getLibrary.mockReturnValue(new Promise((r) => { answer = r; }));
    await visit(`${LIBRARY}?asset=ast_far`);
    expect(api.getAsset).not.toHaveBeenCalled();
    answer({ library_id: "lib_1", name: "Footage", is_public: true });
    await wait(50);
    await wait(50);
    expect(shown()).toBe("far.jpg");
    expect(api.getAsset.mock.calls).toEqual([["ast_far", "lib_1", undefined]]);
    expect(screen.queryByRole("button", { name: "Save search" })).toBeNull();
  });

  it("asks a visitor to sign in for a private library's photo, and comes back to it", async () => {
    api.getApiKey.mockReturnValue(null);
    api.getLibrary.mockRejectedValue(new ApiError(401, "Sign in"));
    await visit(`${LIBRARY}?asset=ast_2`);
    expect(screen.getByText("Sign in")).toBeTruthy();
    expect(search()).toBe(`?next=${LIBRARY}?asset=ast_2`);
    expect(api.getAsset).not.toHaveBeenCalled();
  });
});
