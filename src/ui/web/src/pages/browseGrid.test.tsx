/**
 * What the pages with a grid of clips do alike: load on until the screen is full, say when there's more, narrow to a
 * day from its heading, and look for similar clips from the viewer.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import BrowsePage from "./BrowsePage";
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
  getProject: vi.fn(),
  getProjectVisits: vi.fn(),
  listProjectAssets: vi.fn(),
  listFaces: vi.fn(),
  findSimilar: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  ...api,
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:thumb", isLoading: false, error: null }),
}));
vi.mock("../components/PluginFactsSection", () => ({ PluginFactsSection: () => null }));

const ALL = "/browse";
const LIBRARY = "/libraries/lib_1/browse";
const PROJECT = "/projects/prj_1";
const PUBLIC = "/public/projects/prj_1";
const PAGES = [["every library's page", ALL], ["a library's page", LIBRARY], ["a project's page", PROJECT],
  ["a public project's page", PUBLIC]];

function clip(n: number) {
  return {
    asset_id: `ast_${n}`, library_id: "lib_9", library_name: "Footage", rel_path: `trip/${n}.jpg`, file_size: 1000,
    media_type: "image", width: 1600, height: 1200, taken_at: "2026-04-09T12:00:00Z", status: "described",
    duration_sec: null, camera_make: null, camera_model: null, iso: null, aperture: null, focal_length: null,
    focal_length_35mm: null, lens_model: null, flash_fired: null, gps_lat: null, gps_lon: null, face_count: 0,
    created_at: null, search_context: null,
  };
}
/** Three pages of one photo each: what fits on any screen. */
const PAGE: Record<string, object> = {
  "": { items: [clip(1)], next_cursor: "two" },
  two: { items: [clip(2)], next_cursor: "three" },
  three: { items: [clip(3)], next_cursor: null },
};
const project = {
  project_id: "prj_1", name: "Trip", description: null, cover_asset_id: null, owner_user_id: "usr_1",
  visibility: "private", ownership: "own", sort_order: "taken_at", asset_count: 3, status: "active",
  created_at: "2026-10-07T00:00:00Z", updated_at: "2026-10-07T00:00:00Z",
};
let pages = PAGE;
const page = (cursor?: string | null) => ({ ...pages[cursor ?? ""], sort_order: "taken_at", total_estimate: null, best: null });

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
  pages = PAGE;
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const at = new URL(url, "http://localhost");
    return new Response(JSON.stringify(at.pathname.endsWith("/assets") ? page(at.searchParams.get("after")) : project));
  }));
  localStorage.clear();
  api.getApiKey.mockReturnValue("test-key");
  api.getAsset.mockImplementation(async (id: string) => ({ ...clip(Number(id.slice(4))), ai_tags: [], corrected: [] }));
  api.getLibrary.mockResolvedValue({ library_id: "lib_1", name: "Footage", root_path: "/m", is_public: false });
  api.getLibraryRevision.mockResolvedValue({ library_id: "lib_1", revision: 1, asset_count: 3 });
  api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Footage", root_path: "/m", revision: 1,
                                         last_scan_at: null, status: "active", is_public: false, role: "editor" }]);
  api.listDirectories.mockResolvedValue([]);
  api.queryAssets.mockImplementation(async (_filters: unknown, asked: { after?: string }) => page(asked.after));
  api.getFilteredFacets.mockResolvedValue({ media_types: ["image"], camera_makes: [], camera_models: [],
    lens_models: [], iso_range: [null, null], aperture_range: [null, null], focal_length_range: [null, null],
    has_gps_count: 0, has_face_count: 0 });
  api.lookupRatings.mockResolvedValue({ ratings: {} });
  api.getCurrentUser.mockResolvedValue({ role: "editor" });
  api.getTenantSettings.mockResolvedValue({});
  api.listProjects.mockResolvedValue([]);
  api.getProject.mockResolvedValue(project);
  api.getProjectVisits.mockResolvedValue(null);
  api.listProjectAssets.mockImplementation(async (_id: string, after?: string) => page(after));
  api.listFaces.mockResolvedValue({ faces: [] });
  api.findSimilar.mockResolvedValue({ embedding_available: true,
    hits: [{ asset_id: "ast_7", rel_path: "trip/7.jpg", distance: 0.1, media_type: "image", at_ms: null }] });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

function visit(at: string, contentHeight?: number) {
  window.history.pushState(null, "", at);
  const scroller = document.createElement("div");
  stubLayout(scroller);
  if (contentHeight) Object.defineProperty(scroller, "scrollHeight", { value: contentHeight });
  // The public page scrolls by itself, outside the app's frame.
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1200);
  if (contentHeight) vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(contentHeight);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={scroller}>
        <BrowserRouter>
          <Routes>
            <Route path="/browse" element={<AllPhotosPage />} />
            <Route path="/libraries/:libraryId/browse" element={<BrowsePage />} />
            <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
            <Route path="/public/projects/:projectId" element={<PublicProjectPage />} />
          </Routes>
        </BrowserRouter>
      </ScrollContainerContext.Provider>
    </QueryClientProvider>,
  );
  return { client, scroller };
}
const tiles = () => [...document.querySelectorAll<HTMLElement>("[data-asset-id]")];
const photos = () => tiles().map((t) => t.dataset.assetId).sort();
async function openFirst() {
  await waitFor(() => expect(photos()).toContain("ast_1"));
  fireEvent.click(tiles()[0]);
}
const search = () => decodeURIComponent(window.location.search);

describe.each(PAGES)("%s", (_, at) => {
  it("loads on by itself until the screen is full", async () => {
    visit(at);
    await waitFor(() => expect(photos()).toEqual(["ast_1", "ast_2", "ast_3"]));
  });

  it("loads one page when that fills the screen", async () => {
    visit(at, 5000);
    await waitFor(() => expect(photos()).toEqual(["ast_1"]));
    await new Promise((r) => setTimeout(r, 50));
    expect(photos()).toEqual(["ast_1"]);
  });
});

describe.each([ALL, LIBRARY])("%s", (at) => {
  it("says there are more than it counts", async () => {
    visit(at, 5000);
    expect(await screen.findByText("1+ items")).toBeTruthy();
  });

  it("says how many there are once all are loaded", async () => {
    visit(at);
    expect(await screen.findByText("3 items")).toBeTruthy();
  });

  it("counts photos when only photos are asked for", async () => {
    visit(`${at}?f=media:image`);
    expect(await screen.findByText("3 photos")).toBeTruthy();
  });

  it("narrows to a day from its heading, and keeps the search", async () => {
    pages = { "": { items: [clip(1)], next_cursor: null } };
    visit(`${at}?f=query:boat`);
    fireEvent.click(await screen.findByTitle("Browse all photos from this date"));
    await waitFor(() => expect(search()).toBe("?f=query:boat&f=date:2026-04-09,2026-04-09"));
    await waitFor(() => expect(JSON.stringify(api.queryAssets.mock.lastCall)).toContain("2026-04-09"));
  });
});

describe.each([ALL, LIBRARY])("%s, as the other browse page does", (at) => {
  it("loads the rest of a day that's picked, and picks it", async () => {
    visit(at, 5000);
    fireEvent.click(await screen.findByRole("button", { name: /April 9, 2026/ }));
    expect(screen.getByText("1+")).toBeTruthy(); // how many the day has isn't known yet
    expect(screen.getByText("Selecting… 1")).toBeTruthy();
    expect(await screen.findByText("3 selected")).toBeTruthy(); // from both pages left, without scrolling
    expect(screen.queryByText("1+")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /April 9, 2026/ }));
    expect(screen.queryByText(/selected/)).toBeNull();
  });

  it("doesn't call a day picked whole when the rest of it didn't load, and a click on it tries again", async () => {
    visit(at, 5000);
    const header = await screen.findByRole("button", { name: /April 9, 2026/ });
    api.queryAssets.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    fireEvent.click(header);
    expect((await screen.findByRole("alert")).textContent).toContain("The rest didn't load.");
    expect(screen.getByText("1 selected")).toBeTruthy();
    expect(header.querySelector("svg")).toBeNull(); // not ticked
    fireEvent.click(header);
    expect(await screen.findByText("3 selected")).toBeTruthy();
    expect(header.querySelector("svg")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    ["its header again", () => screen.getByRole("button", { name: /April 9, 2026/ })],
    ["the only clip of it there is", () => screen.getByRole("checkbox", { name: "Select" })],
  ])("loads no more of a day let go of while it loads, by %s", async (_by, again) => {
    visit(at, 5000);
    const header = await screen.findByRole("button", { name: /April 9, 2026/ });
    let second: (page: unknown) => void = () => {};
    api.queryAssets.mockImplementation(() => new Promise((r) => { second = r; }));
    fireEvent.click(header);
    fireEvent.click(again());
    const asked = api.queryAssets.mock.calls.length;
    await act(async () => second({ items: [clip(2)], next_cursor: "p3" }));
    await waitFor(() => expect(photos()).toHaveLength(2));
    expect(screen.queryByText(/select/i)).toBeNull();
    expect(api.queryAssets.mock.calls.length).toBe(asked);
  });

  it("keeps its clips when asking for them again fails", async () => {
    const { client } = visit(at);
    await waitFor(() => expect(photos()).toHaveLength(3));
    api.queryAssets.mockRejectedValue(new TypeError("Failed to fetch"));
    await act(() => client.invalidateQueries({ queryKey: ["unified-query"] }));
    expect(photos()).toHaveLength(3);
    expect(screen.queryByText(/Couldn't reach Lumiverb/)).toBeNull();
  });

  it("knows who's faced in a photo from the grid, before the viewer's own request answers", async () => {
    pages = { "": { items: [{ ...clip(1), face_count: 2 }], next_cursor: null } };
    api.getAsset.mockReturnValue(new Promise(() => {}));
    visit(at);
    await openFirst();
    expect(await screen.findByRole("button", { name: /faces/i })).toBeTruthy();
  });

  it("says when only the filters leave nothing", async () => {
    pages = { "": { items: [], next_cursor: null } };
    visit(`${at}?f=favorite:yes&f=media:video`);
    expect(await screen.findByText("Nothing matches your filters")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear all filters" }));
    await waitFor(() => expect(search()).toBe(""));
    expect(screen.queryByText("Nothing matches your filters")).toBeNull();
  });

  it("reads an old address as today's from the first, one opened later too", async () => {
    visit(`${at}?q=boat&favorite=true`);
    await waitFor(() => expect(search()).toBe("?f=query:boat&f=favorite:yes"));
    act(() => {
      window.history.pushState(null, "", `${at}?media_type=video`);
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    await waitFor(() => expect(search()).toBe("?f=media:video"));
    const asked = api.queryAssets.mock.calls.map(([filters]) => (filters as { type: string }[]).map((f) => f.type));
    for (const types of asked) expect(types.filter((t) => t !== "library")).not.toHaveLength(0);
  });
});

describe("a public library's visitor", () => {
  it("looks and narrows, with nothing to pick or rate", async () => {
    api.getApiKey.mockReturnValue(null);
    api.getLibrary.mockResolvedValue({ library_id: "lib_1", name: "Footage", root_path: null, is_public: true });
    visit(`${LIBRARY}?sort=file_size`);
    await waitFor(() => expect(photos()).toHaveLength(3));
    expect(screen.getByText("Thursday, April 9, 2026").closest("button")).toBeNull();
    expect(screen.queryByRole("checkbox", { name: "Select" })).toBeNull();
    expect(screen.getByTitle("Browse all photos from this date")).toBeTruthy();
    expect(api.lookupRatings).not.toHaveBeenCalled();
    expect(api.queryAssets.mock.calls.every(([, asked]) => (asked as { sort: string }).sort === "taken_at")).toBe(true);
  });

  it("asks for no clips until the library says it's public", async () => {
    api.getApiKey.mockReturnValue(null);
    api.getLibrary.mockReturnValue(new Promise(() => {}));
    visit(LIBRARY);
    await waitFor(() => expect(api.getLibrary).toHaveBeenCalled());
    expect(api.queryAssets).not.toHaveBeenCalled();
    expect(api.getFilteredFacets).not.toHaveBeenCalled();
  });
});

describe("another library", () => {
  it("starts with nothing picked", async () => {
    visit(LIBRARY);
    fireEvent.click(await screen.findByRole("button", { name: /April 9, 2026/ }));
    expect(await screen.findByText("3 selected")).toBeTruthy();
    act(() => {
      window.history.pushState(null, "", "/libraries/lib_2/browse");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    await waitFor(() => expect(JSON.stringify(api.queryAssets.mock.lastCall)).toContain("lib_2"));
    expect(screen.queryByText(/selected/)).toBeNull();
  });
});

describe("Find similar", () => {
  it.each([[ALL, undefined, "In all your libraries"], [PROJECT, undefined, "In all your libraries"],
    [LIBRARY, "lib_1", "In this library"]])(
    "on %s looks where the page does, says so, and opens what's found", async (at, library, said) => {
      visit(at);
      await openFirst();
      fireEvent.click(await screen.findByRole("button", { name: "Find similar" }));
      const found = await screen.findByRole("button", { name: "7.jpg" });
      expect(screen.getByText(said)).toBeTruthy();
      fireEvent.click(found);
      expect(api.findSimilar).toHaveBeenCalledWith(expect.objectContaining({ assetId: "ast_1", libraryId: library }));
      await waitFor(() => expect(api.getAsset.mock.lastCall?.[0]).toBe("ast_7"));
    });

  it("isn't offered to a public project's visitors", async () => {
    visit(PUBLIC);
    await openFirst();
    expect(await screen.findByRole("button", { name: "Close" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Find similar" })).toBeNull();
  });
});
