/**
 * A library's grid: a run of typing in its search is one Back entry, and the tab names the library.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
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

class FakeResizeObserver {
  constructor(private cb: ResizeObserverCallback) {}
  observe(target: Element) {
    this.cb(
      [{ target, contentRect: { width: 1200, height: 800 }, borderBoxSize: [{ inlineSize: 1200, blockSize: 800 }] } as unknown as ResizeObserverEntry],
      this as unknown as ResizeObserver,
    );
  }
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  document.title = "Lumiverb";
  api.getApiKey.mockReturnValue("test-key");
  api.getLibrary.mockResolvedValue({ library_id: "lib_1", name: "Holidays", root_path: "/media/h", is_public: false });
  api.getLibraryRevision.mockResolvedValue({ library_id: "lib_1", revision: 1, asset_count: 0 });
  api.queryAssets.mockResolvedValue({ items: [], next_cursor: null, total_estimate: 0 });
  api.getFilteredFacets.mockResolvedValue({
    media_types: [], camera_makes: [], camera_models: [], lens_models: [], iso_range: [null, null],
    aperture_range: [null, null], focal_length_range: [null, null], has_gps_count: 0, has_face_count: 0,
  });
  api.listDirectories.mockResolvedValue([]);
  api.lookupRatings.mockResolvedValue({ ratings: {} });
  api.getCurrentUser.mockResolvedValue({ role: "editor" });
  api.getTenantSettings.mockResolvedValue({});
  api.listProjects.mockResolvedValue([]);
  api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Holidays", role: "editor" }]);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function Where() {
  const { search } = useLocation();
  return <output data-testid="where">{decodeURIComponent(search)}</output>;
}

function Back() {
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>Back</button>;
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  return render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={document.createElement("div")}>
        <MemoryRouter initialEntries={["/libraries/lib_1/browse"]}>
          <Routes>
            <Route
              path="/libraries/:libraryId/browse"
              element={
                <>
                  <BrowsePage />
                  <Where />
                  <Back />
                </>
              }
            />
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

describe("BrowsePage", () => {
  it("makes a run of typing one Back entry", async () => {
    renderPage();
    await advance(10);
    const box = screen.getByPlaceholderText("Search ...");
    fireEvent.change(box, { target: { value: "cas" } });
    await advance(600);
    fireEvent.change(box, { target: { value: "castle" } });
    await advance(600);
    expect(screen.getByTestId("where").textContent).toBe("?f=query:castle");
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    await advance(0);
    expect(screen.getByTestId("where").textContent).toBe("");
  });

  it("names the library in the tab", async () => {
    renderPage();
    await advance(0);
    expect(document.title).toBe("Holidays · Lumiverb");
  });
});
