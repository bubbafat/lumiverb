/**
 * A search the server won't run for a visitor. Stopped for the time it took (400 search_took_too_long): said
 * under the search box, where the words are changed, and never asked again by itself (a second try, the tab or
 * the network coming back), as it would take as long again. Too busy for it just now
 * (503 search_busy): asked once more after the wait the server asks for, as any failed load is, then said
 * where the photos would be, with Try again.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { focusManager, onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ApiError } from "../api/client";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import { QUERY_DEFAULTS } from "../lib/queryDefaults";
import BrowsePage from "./BrowsePage";

const api = vi.hoisted(() => ({
  getApiKey: vi.fn(),
  getLibrary: vi.fn(),
  getLibraryRevision: vi.fn(),
  queryAssets: vi.fn(),
  getFilteredFacets: vi.fn(),
  listDirectories: vi.fn(),
  lookupRatings: vi.fn(),
  getCurrentUser: vi.fn(),
  getTenantSettings: vi.fn(),
  listProjects: vi.fn(),
  listLibraries: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  ...api,
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:thumb", isLoading: false, error: null }),
}));

const TOO_LONG = "That search took too long. Try fewer words.";
const BUSY = "Search is busy. Try again in a moment.";
const tookTooLong = () => new ApiError(400, TOO_LONG, "search_took_too_long", { max_seconds: 10 });
const busy = () => new ApiError(503, BUSY, "search_busy", {});

const clip = {
  asset_id: "ast_1", library_id: "lib_1", library_name: "Footage", rel_path: "day1/a.mov", file_size: 1000,
  media_type: "video", width: 1920, height: 1080, taken_at: "2026-04-09T12:00:00Z", status: "described",
  duration_sec: 8, camera_make: null, camera_model: null, iso: null, aperture: null, focal_length: null,
  focal_length_35mm: null, lens_model: null, flash_fired: null, gps_lat: null, gps_lon: null, face_count: null,
  created_at: null,
};
const found = { items: [clip], next_cursor: null, total_estimate: 1 };
const facets = {
  media_types: ["video"], camera_makes: [], camera_models: [], lens_models: [], iso_range: [null, null],
  aperture_range: [null, null], focal_length_range: [null, null], has_gps_count: 0, has_face_count: 0,
};

// jsdom has no layout: a ResizeObserver that reports a desktop-width grid.
class FakeResizeObserver {
  constructor(private cb: ResizeObserverCallback) {}
  observe(target: Element) {
    this.cb(
      [{ target, contentRect: { width: 1200, height: 800 } } as unknown as ResizeObserverEntry],
      this as unknown as ResizeObserver,
    );
  }
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  api.getApiKey.mockReturnValue("test-key");
  api.getLibrary.mockResolvedValue({ library_id: "lib_1", name: "Footage", root_path: "/media/footage", is_public: false });
  api.getLibraryRevision.mockResolvedValue({ library_id: "lib_1", revision: 1, asset_count: 1 });
  api.getFilteredFacets.mockResolvedValue(facets);
  api.listDirectories.mockResolvedValue([]);
  api.lookupRatings.mockResolvedValue({ ratings: {} });
  api.getCurrentUser.mockResolvedValue({ role: "editor" });
  api.getTenantSettings.mockResolvedValue({});
  api.listProjects.mockResolvedValue([]);
  api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Trips", role: "editor" }]);
});

afterEach(() => {
  cleanup();
  focusManager.setFocused(undefined);
  onlineManager.setOnline(true);
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

function renderSearch() {
  // The app's own defaults (main.tsx): one more try for a load that failed.
  const client = new QueryClient({ defaultOptions: { queries: QUERY_DEFAULTS } });
  return render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={document.createElement("div")}>
        <MemoryRouter initialEntries={["/libraries/lib_1/browse?f=query:boat"]}>
          <Routes>
            <Route path="/libraries/:libraryId/browse" element={<BrowsePage />} />
          </Routes>
        </MemoryRouter>
      </ScrollContainerContext.Provider>
    </QueryClientProvider>,
  );
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** The tab left and come back to, then the network gone and back: what makes a failed load ask again. */
async function comeBack() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
  act(() => onlineManager.setOnline(false));
  act(() => onlineManager.setOnline(true));
  await advance(10_000);
}

describe("A visitor's search the server won't run", () => {
  it("says one stopped for its time under the search box, and doesn't ask again by itself", async () => {
    api.queryAssets.mockRejectedValue(tookTooLong());
    api.getFilteredFacets.mockRejectedValue(tookTooLong());
    renderSearch();
    await advance(10_000);
    expect(api.queryAssets).toHaveBeenCalledTimes(1);
    expect(api.getFilteredFacets).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("alert").textContent).toBe(TOO_LONG);
    expect(screen.queryByText("Try again")).toBeNull();

    // Nor when the tab or the network comes back.
    await comeBack();
    expect(api.queryAssets).toHaveBeenCalledTimes(1);
    expect(api.getFilteredFacets).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("alert").textContent).toBe(TOO_LONG);
  });

  it("asks once more when search was busy, and shows what the second try finds", async () => {
    api.queryAssets.mockRejectedValueOnce(busy()).mockResolvedValue(found);
    renderSearch();
    await advance(1_500);
    expect(api.queryAssets).toHaveBeenCalledTimes(1);  // the two seconds the server asks for
    await advance(1_000);
    expect(api.queryAssets).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("asks a busy one again when the tab comes back, as any load that failed", async () => {
    api.queryAssets.mockRejectedValue(busy());
    renderSearch();
    await advance(10_000);
    expect(api.queryAssets).toHaveBeenCalledTimes(2);
    await comeBack();
    expect(api.queryAssets.mock.calls.length).toBeGreaterThan(2);
  });

  it("says search is busy where the photos would be, with Try again, when it still is", async () => {
    api.queryAssets.mockRejectedValueOnce(busy()).mockRejectedValueOnce(busy()).mockResolvedValue(found);
    renderSearch();
    await advance(10_000);
    expect(api.queryAssets).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("alert").textContent).toBe(`Couldn't load the photos: ${BUSY} Try again`);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await advance(10_000);
    expect(api.queryAssets).toHaveBeenCalledTimes(3);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
