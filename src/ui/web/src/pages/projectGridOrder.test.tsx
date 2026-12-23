import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import ProjectDetailPage from "./ProjectDetailPage";
import PublicProjectPage from "./PublicProjectPage";

// A project sorted by date taken, as the server sends it: oldest first, an undated clip where its file's time puts it.
// The grid shows the undated one last, under Unknown date, and the lightbox goes through them in that order too.
const sent = [
  { name: "a.jpg", taken_at: "2026-04-09T12:00:00Z" },
  { name: "undated.jpg", taken_at: null },
  { name: "b.jpg", taken_at: "2026-05-01T12:00:00Z" },
];

const api = vi.hoisted(() => ({
  getProject: vi.fn(),
  listProjectAssets: vi.fn(),
  getCurrentUser: vi.fn(),
  getProjectVisits: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  ...api,
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:thumb", isLoading: false, error: null }),
}));
vi.mock("../components/Lightbox", () => ({
  Lightbox: (props: { asset: { asset_id: string }; assets: Array<{ asset_id: string }>; onNavigate: (index: number) => void }) => (
    <div>
      <div data-testid="lightbox">{props.assets.map((a) => a.asset_id).join(",")}</div>
      <div data-testid="showing">{props.asset.asset_id}</div>
      <button onClick={() => props.onNavigate(1)}>Second clip</button>
    </div>
  ),
}));

class FakeResizeObserver {
  constructor(private cb: ResizeObserverCallback) {}
  observe(target: Element) {
    this.cb(
      [{ target, contentRect: { width: 800, height: 800 } } as unknown as ResizeObserverEntry],
      this as unknown as ResizeObserver,
    );
  }
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(800);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** A scroller with more below than a scroll's reach, as a full grid's: the next page waits for a scroll. */
function tallScroller() {
  const scroller = document.createElement("div");
  Object.defineProperty(scroller, "scrollHeight", { value: 5000, configurable: true });
  Object.defineProperty(scroller, "clientHeight", { value: 800, configurable: true });
  return scroller;
}

function inGrid(page: JSX.Element, path: string, route: string, scroller = tallScroller()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={scroller}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path={route} element={page} />
          </Routes>
        </MemoryRouter>
      </ScrollContainerContext.Provider>
    </QueryClientProvider>,
  );
}

const item = ({ name, taken_at }: { name: string; taken_at: string | null }) => ({
  asset_id: name, rel_path: `photos/${name}`, file_size: 1, media_type: "image", width: 400, height: 300,
  taken_at, status: "described", duration_sec: null, camera_make: null, camera_model: null,
});

describe("a project sorted by date taken", () => {
  beforeEach(() => {
    api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role: "editor" });
    api.getProject.mockResolvedValue({
      project_id: "prj_1", name: "Trip", description: null, cover_asset_id: null, owner_user_id: "usr_1",
      visibility: "private", ownership: "own", sort_order: "taken_at", asset_count: 3,
      created_at: "2026-10-07T00:00:00Z", updated_at: "2026-10-07T00:00:00Z", status: "active",
    });
  });

  it("goes through its clips in the lightbox in the grid's order", async () => {
    api.listProjectAssets.mockResolvedValue({ items: sent.map(item), next_cursor: null, sort_order: "taken_at" });
    inGrid(<ProjectDetailPage />, "/projects/prj_1", "/projects/:projectId");
    const pictures = await screen.findAllByRole("img");
    expect(pictures.map((p) => p.getAttribute("alt"))).toEqual(["a.jpg", "b.jpg", "undated.jpg"]);
    fireEvent.click(pictures[0]);
    expect((await screen.findByTestId("lightbox")).textContent).toBe("a.jpg,b.jpg,undated.jpg");
    fireEvent.click(screen.getByRole("button", { name: "Second clip" }));
    expect(screen.getByTestId("showing").textContent).toBe("b.jpg");
  });

  it("does the same on its public page", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = url.includes("/assets")
        ? { items: sent.map(({ name, taken_at }) => ({ asset_id: name, media_type: "image", width: 400, height: 300, taken_at, duration_sec: null })), next_cursor: null, sort_order: "taken_at" }
        : { project_id: "prj_1", name: "Trip", description: null, cover_asset_id: null, asset_count: 3 };
      return new Response(JSON.stringify(body), { status: 200 });
    }));
    const { container } = inGrid(<PublicProjectPage />, "/public/projects/prj_1", "/public/projects/:projectId");
    await screen.findByText("Unknown date");
    await waitFor(() => expect(container.querySelectorAll('img[src="blob:thumb"]')).toHaveLength(3));
    fireEvent.click(container.querySelectorAll('img[src="blob:thumb"]')[0]);
    expect((await screen.findByTestId("lightbox")).textContent).toBe("a.jpg,b.jpg,undated.jpg");
    fireEvent.click(screen.getByRole("button", { name: "Second clip" }));
    expect(screen.getByTestId("showing").textContent).toBe("b.jpg");
  });

  it("only adds at the end as pages come: the undated clips wait for the last", async () => {
    // Page 1 has an undated clip the server placed by its file's time; page 2 a later day.
    api.listProjectAssets.mockImplementation(async (_id: string, after?: string) => (after
      ? { items: [item(sent[2])], next_cursor: null, sort_order: "taken_at" }
      : { items: [item(sent[0]), item(sent[1])], next_cursor: "p2", sort_order: "taken_at" }));
    const scroller = tallScroller();
    inGrid(<ProjectDetailPage />, "/projects/prj_1", "/projects/:projectId", scroller);
    await screen.findByAltText("a.jpg");
    expect(screen.getAllByRole("img").map((p) => p.getAttribute("alt"))).toEqual(["a.jpg"]);
    expect(screen.queryByText("Unknown date")).toBeNull();
    fireEvent.click(screen.getByAltText("a.jpg"));
    expect(screen.getByTestId("lightbox").textContent).toBe("a.jpg");
    scroller.scrollTop = 4000; // near the bottom
    fireEvent.scroll(scroller);
    await waitFor(() => expect(screen.getByTestId("lightbox").textContent).toBe("a.jpg,b.jpg,undated.jpg"));
    scroller.scrollTop = 0; // back to the top: the grid draws the rows near where it's scrolled
    fireEvent.scroll(scroller);
    await waitFor(() =>
      expect(screen.getAllByRole("img").map((p) => p.getAttribute("alt"))).toEqual(["a.jpg", "b.jpg", "undated.jpg"]));
    expect(screen.getByText("Unknown date")).toBeTruthy();
  });

  it("loads on by itself when what it can show is too short to scroll", async () => {
    api.listProjectAssets.mockImplementation(async (_id: string, after?: string) => (after
      ? { items: [item(sent[2])], next_cursor: null, sort_order: "taken_at" }
      : { items: [item(sent[1])], next_cursor: "p2", sort_order: "taken_at" }));  // only an undated one
    const short = document.createElement("div"); // jsdom: no height, nothing to scroll
    inGrid(<ProjectDetailPage />, "/projects/prj_1", "/projects/:projectId", short);
    await screen.findByText("Unknown date");
    expect(screen.getAllByRole("img").map((p) => p.getAttribute("alt"))).toEqual(["b.jpg", "undated.jpg"]);
  });

  it("waits for the last page with the undated clips on its public page too", async () => {
    vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(5000); // a page's scroller with more below
    vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(800);
    const pub = ({ name, taken_at }: { name: string; taken_at: string | null }) =>
      ({ asset_id: name, media_type: "image", width: 400, height: 300, taken_at, duration_sec: null });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = !url.includes("/assets")
        ? { project_id: "prj_1", name: "Trip", description: null, cover_asset_id: null, asset_count: 3 }
        : url.includes("after=p2")
          ? { items: [pub(sent[2])], next_cursor: null, sort_order: "taken_at" }
          : { items: [pub(sent[0]), pub(sent[1])], next_cursor: "p2", sort_order: "taken_at" };
      return new Response(JSON.stringify(body), { status: 200 });
    }));
    const { container } = inGrid(<PublicProjectPage />, "/public/projects/prj_1", "/public/projects/:projectId");
    await screen.findByText("Thursday, April 9, 2026");
    expect(container.querySelectorAll('img[src="blob:thumb"]')).toHaveLength(1);
    expect(screen.queryByText("Unknown date")).toBeNull();
  });
});
