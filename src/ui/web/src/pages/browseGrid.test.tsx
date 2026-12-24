/**
 * What the pages with a grid of clips do alike: load on until the screen is full, say when there's more, narrow to a
 * day from its heading, and look for similar clips from the viewer.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import BrowsePage from "./BrowsePage";
import ProjectDetailPage from "./ProjectDetailPage";
import PublicProjectPage from "./PublicProjectPage";
import UnifiedBrowsePage from "./UnifiedBrowsePage";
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
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } })}>
      <ScrollContainerContext.Provider value={scroller}>
        <BrowserRouter>
          <Routes>
            <Route path="/browse" element={<UnifiedBrowsePage />} />
            <Route path="/libraries/:libraryId/browse" element={<BrowsePage />} />
            <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
            <Route path="/public/projects/:projectId" element={<PublicProjectPage />} />
          </Routes>
        </BrowserRouter>
      </ScrollContainerContext.Provider>
    </QueryClientProvider>,
  );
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

describe("Find similar", () => {
  it.each([[ALL, "lib_9"], [PROJECT, "lib_9"], [LIBRARY, "lib_1"]])(
    "on %s looks in the clip's own library and opens what's found", async (at, library) => {
      visit(at);
      await openFirst();
      fireEvent.click(await screen.findByRole("button", { name: "Find similar" }));
      fireEvent.click(await screen.findByRole("button", { name: "7.jpg" }));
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
