/**
 * What Back does after typing a search, and the tab's title, on the grid across libraries.
 * A run of typing is one Back entry: Back goes to before the search, not through each pause.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import UnifiedBrowsePage from "./UnifiedBrowsePage";

const api = vi.hoisted(() => ({
  listLibraries: vi.fn(),
  queryAssets: vi.fn(),
  getFilteredFacets: vi.fn(),
  lookupRatings: vi.fn(),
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
  api.listLibraries.mockResolvedValue([]);
  api.queryAssets.mockResolvedValue({ items: [], next_cursor: null, total_estimate: 0 });
  api.getFilteredFacets.mockResolvedValue({
    media_types: [], camera_makes: [], camera_models: [], lens_models: [], iso_range: [null, null],
    aperture_range: [null, null], focal_length_range: [null, null], has_gps_count: 0, has_face_count: 0,
  });
  api.lookupRatings.mockResolvedValue({ ratings: {} });
  api.getCurrentUser.mockResolvedValue({ role: "editor" });
  api.getTenantSettings.mockResolvedValue({});
  api.listProjects.mockResolvedValue([]);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

/** The address as the page leaves it, and the browser's Back. */
function Where() {
  const { search } = useLocation();
  return <output data-testid="where">{decodeURIComponent(search)}</output>;
}

function Back() {
  const navigate = useNavigate();
  return (
    <>
      <button onClick={() => navigate(-1)}>Back</button>
      <button onClick={() => navigate(1)}>Forward</button>
    </>
  );
}

/** Another write of the address while a search is typed: a page's own filter click. */
function OtherWrite() {
  const navigate = useNavigate();
  const { search } = useLocation();
  const add = () => {
    const next = new URLSearchParams(search);
    next.append("f", "media:video");
    navigate(`/browse?${next}`);
  };
  return <button onClick={add}>Videos only</button>;
}

function renderPage(at = "/browse") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  return render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={document.createElement("div")}>
        <MemoryRouter initialEntries={["/start", at]} initialIndex={1}>
          <Routes>
            <Route
              path="/browse"
              element={
                <>
                  <UnifiedBrowsePage />
                  <Where />
                  <Back />
                  <OtherWrite />
                </>
              }
            />
            <Route path="/start" element={<p>Before Lumiverb</p>} />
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

const box = () => screen.getByPlaceholderText("Search ...");
const where = () => screen.getByTestId("where").textContent;

/** Typing that pauses long enough to search (half a second). */
async function typeAndPause(text: string) {
  fireEvent.change(box(), { target: { value: text } });
  await advance(600);
}

async function back() {
  fireEvent.click(screen.getByRole("button", { name: "Back" }));
  await advance(0);
}

describe("UnifiedBrowsePage, Back after typing a search", () => {
  it("goes to before the search, not through each pause", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("cas");
    expect(where()).toBe("?f=query:cas");
    await typeAndPause("castle");
    expect(where()).toBe("?f=query:castle");
    await typeAndPause("castles");
    await back();
    expect(where()).toBe("");
    await back();
    expect(screen.getByText("Before Lumiverb")).toBeTruthy();
  });

  it("starts a new entry after Enter", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    fireEvent.keyDown(box(), { key: "Enter" });
    await advance(600);
    await typeAndPause("castles");
    expect(where()).toBe("?f=query:castles");
    await back();
    expect(where()).toBe("?f=query:castle");
    await back();
    expect(where()).toBe("");
  });

  it("joins a pause still waiting when Enter is pressed, and adds nothing more", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("cas");
    fireEvent.change(box(), { target: { value: "castle" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    await advance(0);
    expect(where()).toBe("?f=query:castle");  // at once
    await advance(600);
    await back();
    expect(where()).toBe("");
  });

  it("adds nothing for a second Enter before the page draws", async () => {
    renderPage();
    await advance(0);
    fireEvent.change(box(), { target: { value: "castle" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    fireEvent.keyDown(box(), { key: "Enter" });
    await advance(600);
    await back();
    expect(where()).toBe("");
  });

  it("drops a pause still waiting when Back is pressed, and shows what that entry searched", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    fireEvent.blur(box());
    fireEvent.focus(box());
    await typeAndPause("bridge");
    fireEvent.change(box(), { target: { value: "bridges" } });
    await back();
    expect((box() as HTMLInputElement).value).toBe("castle");
    await advance(600);
    expect(where()).toBe("?f=query:castle");
    await back();
    expect(where()).toBe("");
  });

  it("starts a new entry when typing after Forward onto a search", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    await back();
    fireEvent.click(screen.getByRole("button", { name: "Forward" }));
    await advance(0);
    expect(where()).toBe("?f=query:castle");
    expect((box() as HTMLInputElement).value).toBe("castle");
    await typeAndPause("castles");
    await back();
    expect(where()).toBe("?f=query:castle");
  });

  it("starts a new entry when typing again soon after leaving the box", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("cas");
    fireEvent.change(box(), { target: { value: "cast" } });
    fireEvent.blur(box());
    fireEvent.focus(box());
    await typeAndPause("castle");
    expect(where()).toBe("?f=query:castle");
    await back();
    expect(where()).toBe("?f=query:cas");
  });

  it("gives the clear button its own entry, so Back brings the search back", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    fireEvent.blur(box());
    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    await advance(600);
    expect(where()).toBe("");
    await back();
    expect(where()).toBe("?f=query:castle");
  });

  it("starts a new entry after leaving the box", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    fireEvent.blur(box());
    fireEvent.focus(box());
    await typeAndPause("castles");
    await back();
    expect(where()).toBe("?f=query:castle");
  });

  it("writes what was typed just before leaving the box into the same entry", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("cas");
    fireEvent.change(box(), { target: { value: "castle" } });
    fireEvent.blur(box());
    await advance(600);
    expect(where()).toBe("?f=query:castle");
    fireEvent.focus(box());
    await typeAndPause("castles");
    await back();
    expect(where()).toBe("?f=query:castle");
    await back();
    expect(where()).toBe("");
  });

  it("starts a new entry after anything else writes the address", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    fireEvent.click(screen.getByRole("button", { name: "Videos only" }));
    await advance(0);
    await typeAndPause("castles");
    expect(where()).toBe("?f=media:video&f=query:castles");
    await back();
    expect(where()).toBe("?f=query:castle&f=media:video");
  });

  it("starts a new entry after a filter is picked in the bar", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    fireEvent.click(screen.getByRole("button", { name: "Videos" }));
    await advance(0);
    await typeAndPause("castles");
    expect(where()).toBe("?f=media:video&f=query:castles");
    await back();
    expect(where()).toBe("?f=query:castle&f=media:video");
    await back();
    expect(where()).toBe("?f=query:castle");
  });

  it("gives what was typed before a filter click its own entry after the filter's", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    fireEvent.change(box(), { target: { value: "castles" } });
    fireEvent.click(screen.getByRole("button", { name: "Videos" }));
    await advance(0);  // the page draws the click, as a browser does within a frame
    await advance(600);
    expect(where()).toBe("?f=media:video&f=query:castles");
    await back();
    expect(where()).toBe("?f=query:castle&f=media:video");
  });

  it("starts a new entry after Back", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    await back();
    expect(where()).toBe("");
    await typeAndPause("bridge");
    await back();
    expect(where()).toBe("");
  });

  it("adds no entry for a search the address already has", async () => {
    renderPage("/browse?f=query:castle");
    await advance(0);
    fireEvent.change(box(), { target: { value: "castle " } });
    fireEvent.keyDown(box(), { key: "Enter" });
    await advance(600);
    await back();
    expect(screen.getByText("Before Lumiverb")).toBeTruthy();
  });

  it("clearing the box is part of the run", async () => {
    renderPage();
    await advance(0);
    await typeAndPause("castle");
    await typeAndPause("");
    expect(where()).toBe("");
    await back();
    expect(where()).toBe("");
    await back();
    expect(screen.getByText("Before Lumiverb")).toBeTruthy();
  });
});

describe("UnifiedBrowsePage, under the browser's own history", () => {
  it("keeps a run of typing to one entry, and Back leaves the search", async () => {
    window.history.replaceState(null, "", "/browse");
    const startLength = window.history.length;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
    render(
      <QueryClientProvider client={client}>
        <ScrollContainerContext.Provider value={document.createElement("div")}>
          <BrowserRouter>
            <UnifiedBrowsePage />
            <Where />
          </BrowserRouter>
        </ScrollContainerContext.Provider>
      </QueryClientProvider>,
    );
    await advance(0);
    await typeAndPause("cas");
    await typeAndPause("castle");
    expect(window.location.search).toBe("?f=query%3Acastle");
    expect(window.history.length).toBe(startLength + 1);
    expect(window.history.state?.usr?.searchRun).toBeTruthy();
    await act(async () => {
      const popped = new Promise((r) => window.addEventListener("popstate", r, { once: true }));
      window.history.back();
      await vi.advanceTimersByTimeAsync(10);
      await popped;
    });
    expect(where()).toBe("");
    expect((box() as HTMLInputElement).value).toBe("");
  });
});

describe("UnifiedBrowsePage's title", () => {
  it("names the page", async () => {
    renderPage();
    await advance(0);
    expect(document.title).toBe("All Photos · Lumiverb");
  });

  it("names favorites", async () => {
    renderPage("/browse?f=favorite:yes");
    await advance(0);
    expect(document.title).toBe("Favorites · Lumiverb");
  });
});
