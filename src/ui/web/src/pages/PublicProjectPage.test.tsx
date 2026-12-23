import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import PublicProjectPage from "./PublicProjectPage";

const imageCalls: Array<Record<string, unknown> | undefined> = [];
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: (_id: string, _type: string, opts?: Record<string, unknown>) => {
    imageCalls.push(opts);
    return { url: "blob:thumb", isLoading: false, error: null };
  },
}));

// jsdom has no layout: give every element a size and a ResizeObserver that
// reports it, so the grid can measure itself the way a browser would.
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

function asset(id: string) {
  return { asset_id: id, media_type: "image", width: 1600, height: 1200, taken_at: "2026-04-09T12:00:00Z", duration_sec: null };
}

const fetchMock = vi.fn();

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.stubGlobal("fetch", fetchMock);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(800);
  // A scroller with more below than a scroll's reach, as a full grid's: the next page waits for a scroll.
  vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(5000);
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(800);
  fetchMock.mockImplementation(async (url: string) => {
    const body = url.includes("/assets")
      ? url.includes("after=c1")
        ? { items: [asset("ast_3")], next_cursor: null, sort_order: "manual" }
        : { items: [asset("ast_1"), asset("ast_2")], next_cursor: "c1", sort_order: "manual" }
      : { project_id: "prj_1", name: "Shared", description: null, asset_count: 3 };
    return new Response(JSON.stringify(body), { status: 200 });
  });
});

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function renderPage(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/public/projects/prj_1"]}>
        <Routes>
          <Route path="/public/projects/:projectId" element={<PublicProjectPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const thumbs = (root: HTMLElement) => root.querySelectorAll('img[src="blob:thumb"]');

describe("PublicProjectPage", () => {
  it("asks for each clip's media through the project, not as a library", async () => {
    imageCalls.length = 0;
    renderPage();
    await waitFor(() => expect(imageCalls.length).toBeGreaterThan(0));
    for (const opts of imageCalls) {
      expect(opts).toMatchObject({ isPublic: true, publicProjectId: "prj_1" });
      expect(opts?.publicLibraryId).toBeUndefined();
    }
  });

  it("shows the clips when the project loads after the first render", async () => {
    // A cold load renders "Loading..." first, so the grid mounts later.
    const { container } = renderPage();
    await waitFor(() => expect(thumbs(container).length).toBe(2));
  });

  it("loads the next page when scrolled near the bottom", async () => {
    const { container } = renderPage();
    await waitFor(() => expect(thumbs(container).length).toBe(2));
    const scroller = container.querySelector(".overflow-y-auto") as HTMLElement;
    Object.defineProperty(scroller, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(scroller, "clientHeight", { value: 800, configurable: true });
    scroller.scrollTop = 100;
    fireEvent.scroll(scroller);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("after=c1")));
  });

  it("loads the next page without a scroll when the grid is too short to scroll", async () => {
    vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(800); // all of it in view
    const { container } = renderPage();
    await waitFor(() => expect(thumbs(container).length).toBe(3));
  });

  it("waits for a scroll while there's more below than its reach", async () => {
    const { container } = renderPage();
    await waitFor(() => expect(thumbs(container).length).toBe(2));
    await new Promise((r) => setTimeout(r, 20)); // a load would have started by now
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("after=c1"))).toBe(false);
  });
});


describe("PublicProjectPage's visit (ADR-025)", () => {
  it("says the site its visitor came from with its first request, and nothing for this site", async () => {
    vi.spyOn(document, "referrer", "get").mockReturnValue("https://www.facebook.com/a/post");
    renderPage();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const project = fetchMock.mock.calls.map(([u]) => String(u)).find((u) => !u.includes("/assets"));
    expect(project).toBe("/v1/public/projects/prj_1?from=www.facebook.com");
    cleanup();
    fetchMock.mockClear();
    vi.spyOn(document, "referrer", "get").mockReturnValue(`${window.location.origin}/projects/prj_1`);
    renderPage();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(fetchMock.mock.calls.map(([u]) => String(u))).toContain("/v1/public/projects/prj_1");
  });
});

describe("PublicProjectPage when something doesn't load", () => {
  // The project's own answer, then the real one for the rest.
  function projectAnswers(first: () => Promise<Response>) {
    const real = fetchMock.getMockImplementation()!;
    let answered = false;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (!url.includes("/assets") && !answered) { answered = true; return first(); }
      return real(url, init);
    });
  }

  it("says not found only when the server says so", async () => {
    projectAnswers(async () => new Response(JSON.stringify({ detail: "Project not found" }), { status: 404 }));
    renderPage();
    expect(await screen.findByText("Project not found")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says a project that didn't load didn't load, and loads it on Try again", async () => {
    projectAnswers(async () => new Response("<html>Bad Gateway</html>", { status: 502 }));
    const { container } = renderPage();
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't load this project.");
    expect(screen.queryByText("Project not found")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Shared")).toBeTruthy();
    await waitFor(() => expect(thumbs(container).length).toBe(2));
  });

  it("says so when there's no connection, rather than not found", async () => {
    projectAnswers(async () => { throw new TypeError("Failed to fetch"); });
    renderPage();
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't load this project.");
  });

  it("says what's in it didn't load, not that it's empty, and loads it on Try again", async () => {
    const real = fetchMock.getMockImplementation()!;
    let failed = false;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.includes("/assets") && !failed) { failed = true; return new Response("{}", { status: 500 }); }
      return real(url, init);
    });
    const { container } = renderPage();
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't load what's in this project.");
    expect(screen.queryByText("This project is empty.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(thumbs(container).length).toBe(2));
  });

  it("loads both again on Try again when neither came", async () => {
    const real = fetchMock.getMockImplementation()!;
    let offline = true;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (offline) throw new TypeError("Failed to fetch");
      return real(url, init);
    });
    const { container } = renderPage();
    await screen.findByRole("alert");
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/assets"))).toBe(true));
    offline = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(thumbs(container).length).toBe(2));
  });

  it("shows it's loading again while it tries", async () => {
    let answer!: (r: Response) => void;
    let calls = 0;
    const real = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.includes("/assets")) return real(url, init);
      calls += 1;
      if (calls === 1) return new Response("{}", { status: 502 });
      return new Promise<Response>((r) => { answer = r; });
    });
    renderPage();
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Loading...")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    answer(new Response(JSON.stringify({ project_id: "prj_1", name: "Shared", description: null, asset_count: 3 }),
                        { status: 200 }));
    expect(await screen.findByText("Shared")).toBeTruthy();
  });

  it("keeps a project already shown when fetching it again fails, and says not found once the server does", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { container } = renderPage(client);
    await waitFor(() => expect(thumbs(container).length).toBe(2));
    const real = fetchMock.getMockImplementation()!;
    let answer = () => new Response("<html>Bad Gateway</html>", { status: 502 });
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      url.includes("/assets") ? real(url, init) : answer());
    // The failure lands, and its update (sent on a timer) reaches the page.
    await act(async () => {
      await client.refetchQueries({ queryKey: ["public-project", "prj_1"] });
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(client.getQueryState(["public-project", "prj_1"])?.status).toBe("error");
    expect(screen.getByText("Shared")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    answer = () => new Response(JSON.stringify({ detail: "Project not found" }), { status: 404 });
    await act(() => client.refetchQueries({ queryKey: ["public-project", "prj_1"] }));
    expect(await screen.findByText("Project not found")).toBeTruthy();
  });

  it("says not found when the project went between its two answers", async () => {
    const real = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      url.includes("/assets") ? new Response(JSON.stringify({ detail: "Project not found" }), { status: 404 })
        : real(url, init));
    renderPage();
    expect(await screen.findByText("Project not found")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("still says an empty project is empty", async () => {
    const real = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      url.includes("/assets") ? new Response(JSON.stringify({ items: [], next_cursor: null }), { status: 200 }) : real(url, init));
    renderPage();
    expect(await screen.findByText("This project is empty.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("PublicProjectPage's grid follows its clips' sort", () => {
  function sortedBy(sort: string) {
    fetchMock.mockImplementation(async (url: string) => {
      const body = url.includes("/assets")
        ? { items: [{ ...asset("ast_1"), taken_at: "2026-04-09T12:00:00Z" }, { ...asset("ast_2"), taken_at: "2026-05-01T12:00:00Z" }], next_cursor: null, sort_order: sort }
        : { project_id: "prj_1", name: "Shared", description: null, asset_count: 2 };
      return new Response(JSON.stringify(body), { status: 200 });
    });
  }

  it("shows a manual project as one grid, with no day headers", async () => {
    sortedBy("manual");
    const { container } = renderPage();
    await waitFor(() => expect(thumbs(container)).toHaveLength(2));
    expect(container.querySelector('[style*="translateY(0px)"]')?.querySelector("img")).toBeTruthy();  // no blank header
    expect(screen.queryByText("Thursday, April 9, 2026")).toBeNull();
    expect(screen.queryByText("Friday, May 1, 2026")).toBeNull();
  });

  it("shows a project sorted by date taken by day, oldest day first", async () => {
    sortedBy("taken_at");
    renderPage();
    const april = await screen.findByText("Thursday, April 9, 2026");
    const may = screen.getByText("Friday, May 1, 2026");
    expect(april.compareDocumentPosition(may) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
