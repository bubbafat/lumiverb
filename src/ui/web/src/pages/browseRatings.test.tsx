/**
 * Whose ratings the two browse pages show: every clip on them, however far down, a search's best matches and
 * the open one, though the days haven't reached them. A clip is offered for rating once its own is known.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type { AssetPageItem, AssetRating } from "../api/types";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import BrowsePage from "./BrowsePage";
import UnifiedBrowsePage from "./UnifiedBrowsePage";
import { gridHeight, scrollTo, stubLayout } from "./scrolledGrid.testutil";

const api = vi.hoisted(() => ({
  getApiKey: vi.fn(),
  getLibrary: vi.fn(),
  getLibraryRevision: vi.fn(),
  listLibraries: vi.fn(),
  listDirectories: vi.fn(),
  queryAssets: vi.fn(),
  getFilteredFacets: vi.fn(),
  lookupRatings: vi.fn(),
  rateAsset: vi.fn(),
  getCurrentUser: vi.fn(),
  getTenantSettings: vi.fn(),
  listProjects: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  ...api,
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:thumb", isLoading: false, error: null }),
}));
// The open clip, as the page hands it over, and a similar one to go to.
vi.mock("../components/Lightbox", () => ({
  Lightbox: ({ asset, rating, onRatingChange, onSimilarClick }: {
    asset: AssetPageItem; rating?: AssetRating; onRatingChange?: unknown; onSimilarClick?: (a: AssetPageItem) => void;
  }) => (
    <div role="dialog">
      <p>{`${asset.asset_id}: ${rating ? `${rating.stars} stars` : "not known"}, ${onRatingChange ? "" : "not "}offered`}</p>
      <button type="button" onClick={() => onSimilarClick?.({ ...asset, asset_id: "ast_similar" })}>similar</button>
    </div>
  ),
}));

function clip(name: string) {
  return {
    asset_id: `ast_${name}`, library_id: "lib_1", library_name: "Footage", rel_path: `trip/${name}.jpg`,
    file_size: 1000, media_type: "image", width: 1600, height: 1200, taken_at: "2026-04-09T12:00:00Z",
    status: "described", duration_sec: null, camera_make: null, camera_model: null, iso: null, aperture: null,
    focal_length: null, focal_length_35mm: null, lens_model: null, flash_fired: null, gps_lat: null, gps_lon: null,
    face_count: null, created_at: null, search_context: null,
  };
}

const RATED: Record<string, AssetRating> = {
  ast_600: { favorite: true, stars: 0, color: null },
  ast_best0: { favorite: true, stars: 0, color: null },
  ast_similar: { favorite: false, stars: 4, color: null },
};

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
  api.getApiKey.mockReturnValue("test-key");
  api.getLibrary.mockResolvedValue({ library_id: "lib_1", name: "Footage", root_path: "/m", is_public: false });
  api.getLibraryRevision.mockResolvedValue({ library_id: "lib_1", revision: 1, asset_count: 600 });
  api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Footage", root_path: "/m", revision: 1,
                                         last_scan_at: null, status: "active", is_public: false }]);
  api.listDirectories.mockResolvedValue([]);
  api.queryAssets.mockImplementation(async (_f: unknown, opts?: { best?: number }) => ({
    items: Array.from({ length: 600 }, (_, i) => clip(String(i + 1))), next_cursor: null, total_estimate: 600,
    best: opts?.best ? { items: [clip("best0"), clip("best1")], total: 2 } : null,
  }));
  api.getFilteredFacets.mockResolvedValue({ media_types: ["image"], camera_makes: [], camera_models: [],
    lens_models: [], iso_range: [null, null], aperture_range: [null, null], focal_length_range: [null, null],
    has_gps_count: 0, has_face_count: 0 });
  api.lookupRatings.mockImplementation(async (ids: string[]) => ({
    ratings: Object.fromEntries(ids.filter((id) => id in RATED).map((id) => [id, RATED[id]])),
  }));
  api.rateAsset.mockResolvedValue({});
  api.getCurrentUser.mockResolvedValue({ role: "editor" });
  api.getTenantSettings.mockResolvedValue({});
  api.listProjects.mockResolvedValue([]);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

async function open(at: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  const scroller = document.createElement("div");
  stubLayout(scroller);
  render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={scroller}>
        <MemoryRouter initialEntries={[at]}>
          <Routes>
            <Route path="/browse" element={<UnifiedBrowsePage />} />
            <Route path="/libraries/:libraryId/browse" element={<BrowsePage />} />
          </Routes>
        </MemoryRouter>
      </ScrollContainerContext.Provider>
    </QueryClientProvider>,
  );
  await wait(100);
  await wait(100);
  return scroller;
}

const tile = (name: string) => screen.getByAltText(`${name}.jpg`).closest("button")!;

describe.each([["every library's page", "/browse"], ["a library's page", "/libraries/lib_1/browse"]])("%s", (_, at) => {
  it("shows the 600th clip's heart, and takes it away when it's tapped", async () => {
    const scroller = await open(at);
    await scrollTo(scroller, gridHeight());
    await wait(100);
    fireEvent.click(within(tile("600")).getByRole("button", { name: "Remove from favorites" }));
    await wait(10);
    expect(api.rateAsset).toHaveBeenCalledWith("ast_600", { favorite: false });
    expect(within(tile("600")).getByRole("button", { name: "Add to favorites" })).toBeTruthy();
  });

  it("shows a best match's heart, though the days haven't reached it", async () => {
    await open(`${at}?f=query:dundee`);
    expect(within(tile("best0")).getByRole("button", { name: "Remove from favorites" })).toBeTruthy();
    expect(within(tile("best1")).getByRole("button", { name: "Add to favorites" })).toBeTruthy();
  });

  it("offers a clip for rating once its own is known", async () => {
    let answer!: (v: object) => void;
    api.lookupRatings.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    await open(at);
    fireEvent.click(tile("1"));
    await wait(10);
    expect(within(tile("1")).queryByRole("button", { name: /favorites/ })).toBeNull();
    expect(within(screen.getByRole("dialog")).getByText("ast_1: not known, not offered")).toBeTruthy();
    answer({ ratings: { ast_1: { favorite: true, stars: 2, color: null } } });
    await wait(10);
    expect(within(tile("1")).getByRole("button", { name: "Remove from favorites" })).toBeTruthy();
    expect(within(screen.getByRole("dialog")).getByText("ast_1: 2 stars, offered")).toBeTruthy();
  });
});

it("a library's page shows the rating of a similar clip opened from another, asking only about it", async () => {
  await open("/libraries/lib_1/browse");
  fireEvent.click(tile("1"));
  await wait(10);
  fireEvent.click(screen.getByRole("button", { name: "similar" }));
  await wait(10);
  await wait(10);
  expect(within(screen.getByRole("dialog")).getByText("ast_similar: 4 stars, offered")).toBeTruthy();
  expect(api.lookupRatings.mock.calls.map(([ids]) => ids.length)).toEqual([600, 1]);
});
