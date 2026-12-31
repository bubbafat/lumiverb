import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { FilterBar } from "./FilterBar";
import { ApiError, queryAssets, searchRefusal } from "../api/client";
import { QUERY_DEFAULTS } from "../lib/queryDefaults";

const fetchMock = vi.fn();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockResolvedValue(new Response(JSON.stringify({ items: [] }), { status: 200 }));
  try {
    localStorage.setItem("lv_show_filters", "true");
  } catch {
    /* ignore */
  }
});

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const facets = {
  media_types: ["video"], camera_makes: [], camera_models: [], lens_models: [],
  iso_range: [null, null], aperture_range: [null, null], focal_length_range: [null, null],
  has_gps_count: 0, has_face_count: 0,
};

function renderBar(isPublic: boolean, counts: { cut_off_count?: number } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <FilterBar
          filters={[]}
          sort="taken_at"
          dir="desc"
          onSetFilter={() => {}}
          onSetSort={() => {}}
          onClearAll={() => {}}
          facets={{ ...facets, ...counts }}
          onSaveAsProject={() => {}}
          isPublic={isPublic}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function openFilters() {
  const toggle = screen.queryByTitle("Show filters");
  if (toggle) fireEvent.click(toggle);
}

describe("Incomplete files", () => {
  it("is offered only when there are some, and never to a visitor", () => {
    renderBar(false, { cut_off_count: 3 });
    openFilters();
    expect(screen.getByLabelText("Incomplete files (3)")).toBeTruthy();
    cleanup();
    renderBar(false, { cut_off_count: 0 });
    openFilters();
    expect(screen.queryByLabelText(/Incomplete files/)).toBeNull();
    cleanup();
    renderBar(true, { cut_off_count: 3 });
    openFilters();
    expect(screen.queryByLabelText(/Incomplete files/)).toBeNull();
  });
});

describe("FilterBar for a public page's visitor", () => {
  it("offers no rating or people filters, which belong to signed-in people", () => {
    renderBar(true);
    openFilters();
    expect(screen.queryByText("Favorites")).toBeNull();
    expect(screen.queryByText("Rating")).toBeNull();
    expect(screen.queryByTitle("3 stars")).toBeNull();
    expect(screen.queryByPlaceholderText("Search people...")).toBeNull();
  });

  it("doesn't look people up while a visitor types", () => {
    renderBar(true);
    const search = screen.getAllByRole("searchbox")[0] ?? screen.getAllByRole("textbox")[0];
    fireEvent.focus(search);
    fireEvent.change(search, { target: { value: "ann" } });
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/people"))).toBe(false);
  });

  it("signed in, they're all there", () => {
    renderBar(false);
    openFilters();
    screen.getByText("Favorites");
    screen.getByTitle("3 stars");
  });
});

describe("FilterBar's search box", () => {
  function renderSearch(filters: { type: string; value: string }[], onSetFilter: () => void) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <FilterBar filters={filters} sort="taken_at" dir="desc" onSetFilter={onSetFilter} onSetSort={() => {}}
                     onClearAll={() => {}} facets={facets} onSaveAsProject={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    return screen.getAllByRole("searchbox")[0] as HTMLInputElement;
  }

  it("has one clear button, its own, which clears the search", () => {
    const onSetFilter = vi.fn();
    const box = renderSearch([{ type: "query", value: "doctor" }], onSetFilter);
    // Robert, Oct 29: a blue × beside ours. A search box gets the browser's own clear button: hidden.
    expect(box.className).toContain("[&::-webkit-search-cancel-button]:appearance-none");
    expect(box.value).toBe("doctor");
    const clear = screen.getAllByRole("button", { name: "Clear search" });
    expect(clear).toHaveLength(1);
    fireEvent.click(clear[0]);
    expect(onSetFilter).toHaveBeenCalledWith("query", null);
    expect(box.value).toBe("");
  });

  it("clears what's typed without writing the address when it has no search", () => {
    const onSetFilter = vi.fn();
    const box = renderSearch([], onSetFilter);
    fireEvent.change(box, { target: { value: "doc" } });
    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect(box.value).toBe("");
    expect(onSetFilter).not.toHaveBeenCalled();
  });
});

describe("FilterBar's Photos nearby", () => {
  function barNear(near: string) {
    const onSetFilter = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <FilterBar filters={[{ type: "near", value: near }]} sort="taken_at" dir="desc" onSetFilter={onSetFilter}
            onSetSort={() => {}} onClearAll={() => {}} facets={facets} isPublic={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    return onSetFilter;
  }

  it("changes how far it looks on its chip, the filters closed, and clears it there", () => {
    try {
      localStorage.setItem("lv_show_filters", "false");
    } catch {
      /* ignore */
    }
    const onSetFilter = barNear("40.6892,-74.0445,1");
    const distance = screen.getByLabelText("Distance") as HTMLSelectElement;
    expect(distance.value).toBe("1");
    expect(Array.from(distance.options).map((o) => o.text)).toContain("500 km");
    fireEvent.change(distance, { target: { value: "25" } });
    expect(onSetFilter).toHaveBeenCalledWith("near", "40.6892,-74.0445,25");
    fireEvent.click(screen.getByRole("button", { name: "Clear distance" }));
    expect(onSetFilter).toHaveBeenCalledWith("near", null);
  });

  it("shows a distance from a link that isn't one of its own, in order", () => {
    barNear("40.6892,-74.0445,3");
    const distance = screen.getByLabelText("Distance") as HTMLSelectElement;
    expect(distance.value).toBe("3");
    const shown = Array.from(distance.options).map((o) => o.value);
    expect(shown.indexOf("3")).toBe(shown.indexOf("2") + 1);
  });
});

describe("A search the server refuses", () => {
  it("is said under the search box, in the server's words", async () => {
    const said = "A search is at most 32 words; this one has 40. Leave some out.";
    fetchMock.mockResolvedValue(new Response(JSON.stringify({
      error: { code: "search_too_long", message: said, details: { max_words: 32, max_searches: 16 } },
    }), { status: 400 }));
    const refused = await queryAssets([{ type: "query", value: "word ".repeat(40) }]).catch((e: unknown) => e);
    expect(searchRefusal(refused)).toBe(said);
    expect(searchRefusal(new ApiError(500, "boom", "internal_error"))).toBeNull();
    expect(searchRefusal(null)).toBeNull();

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <FilterBar filters={[{ type: "query", value: "word ".repeat(40) }]} sort="taken_at" dir="desc"
            onSetFilter={() => {}} onSetSort={() => {}} onClearAll={() => {}} facets={facets}
            searchError={searchRefusal(refused)} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole("alert").textContent).toBe(said);
  });

  it("says a NUL character the server refused there too", async () => {
    const said = "Nothing sent to Lumiverb can hold a NUL character (\\0): send it without one.";
    fetchMock.mockResolvedValue(new Response(JSON.stringify({
      error: { code: "not_text", message: said, details: { found: "nul", in: "query" } },
    }), { status: 400 }));
    const refused = await queryAssets([{ type: "query", value: "a\u0000b" }]).catch((e: unknown) => e);
    expect(searchRefusal(refused)).toBe(said);
  });

  it("says a visitor's search stopped for its time there too", async () => {
    const said = "That search took too long. Try fewer words.";
    fetchMock.mockResolvedValue(new Response(JSON.stringify({
      error: { code: "search_took_too_long", message: said, details: { max_seconds: 10 } },
    }), { status: 400 }));
    const refused = await queryAssets([{ type: "query", value: "boat" }]).catch((e: unknown) => e);
    expect(searchRefusal(refused)).toBe(said);
  });

  it("is never asked again by itself, as a search the server was too busy for is, once", () => {
    const { retry, retryDelay } = QUERY_DEFAULTS;
    for (const code of ["search_too_long", "search_took_too_long", "not_text"]) {
      expect(retry(0, new ApiError(400, "no", code))).toBe(false);
    }
    const busy = new ApiError(503, "Search is busy. Try again in a moment.", "search_busy");
    expect(searchRefusal(busy)).toBeNull();
    expect([retry(0, busy), retry(1, busy)]).toEqual([true, false]);
    expect([retry(0, new TypeError("Failed to fetch")), retry(1, new ApiError(500, "boom"))]).toEqual([true, false]);
    // The busy one waits what the server asks for; any other, what react-query waits.
    expect([retryDelay(0, busy), retryDelay(0, new ApiError(500, "boom")), retryDelay(1, new TypeError("x"))])
      .toEqual([2000, 1000, 2000]);
  });

  it("says nothing when nothing was refused", () => {
    renderBar(false);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("FilterBar saving a search", () => {
  function barWith(filters: { type: string; value: string }[], onSaveAsProject = vi.fn(), folder?: string) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <FilterBar filters={filters} sort="taken_at" dir="desc" onSetFilter={() => {}} onSetSort={() => {}}
            onClearAll={() => {}} facets={facets} onSaveAsProject={onSaveAsProject} folder={folder} isPublic={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    return onSaveAsProject;
  }

  it("a folder's search can be saved as a project", () => {
    const save = barWith([{ type: "library", value: "lib_1" }, { type: "path", value: "Shoots/2026" }]);
    fireEvent.click(screen.getByRole("button", { name: "Save as project" }));
    expect(save).toHaveBeenCalled();
    screen.getByRole("button", { name: "Clear filters" });
  });

  it("a folder picked in the library's tree can be saved as a project", () => {
    // The library page narrows by ?path=, outside the filters.
    const save = barWith([{ type: "library", value: "lib_1" }], vi.fn(), "Shoots/2026");
    fireEvent.click(screen.getByRole("button", { name: "Save as project" }));
    expect(save).toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();  // nothing to clear
  });

  it("a library alone isn't a search to save", () => {
    barWith([{ type: "library", value: "lib_1" }]);
    expect(screen.queryByRole("button", { name: "Save as project" })).toBeNull();
  });
});

describe("A search understood", () => {
  const understood = [
    { kind: "kind", words: "photos", label: "photos" },
    { kind: "person", words: "art", label: "Arthur Tuttle" },
    { kind: "place", words: "anaheim", label: "Anaheim" },
  ] as const;

  function renderUnderstood(onSetFilter: (type: string, value: string | null) => void) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <FilterBar filters={[{ type: "query", value: "photos of art in Anaheim" }]} sort="taken_at" dir="desc"
            onSetFilter={onSetFilter} onSetSort={() => {}} onClearAll={() => {}} facets={facets}
            understood={[...understood]} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  it("says what it was taken for, a card each", () => {
    renderUnderstood(() => {});
    const said = screen.getByLabelText("Searched for").textContent ?? "";
    expect(said).toContain("Arthur Tuttle");
    expect(said).toContain("Anaheim");
    expect(said).toContain("photos");
  });

  it("dismissing a card searches its words as words", () => {
    const onSetFilter = vi.fn();
    renderUnderstood(onSetFilter);
    fireEvent.click(screen.getByRole("button", { name: "Not Arthur Tuttle: search “art” as words" }));
    expect(onSetFilter).toHaveBeenCalledWith("query", 'photos of "art" in Anaheim');
  });
});

describe("AI-assisted search", () => {
  function renderAssist(onSetFilter: (type: string, value: string | null) => void, filters = [
    { type: "query", value: "snacks" },
  ], understood: { kind: "also" | "words"; words: string; label: string }[] | null = null) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <FilterBar filters={filters} sort="taken_at" dir="desc" onSetFilter={onSetFilter} onSetSort={() => {}}
            onClearAll={() => {}} facets={facets} canAssist understood={understood} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  afterEach(() => {
    try {
      localStorage.removeItem("lv_assist");
    } catch { /* ignore */ }
  });

  it("has no AI switch where the account doesn't let searches ask", () => {
    renderBar(false);
    expect(screen.queryByRole("button", { name: "AI" })).toBeNull();
  });

  it("the AI switch asks for assistance, and the browser remembers it", () => {
    const onSetFilter = vi.fn();
    renderAssist(onSetFilter);
    const toggle = screen.getByRole("button", { name: "AI" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(toggle);
    expect(onSetFilter).toHaveBeenCalledWith("assist", "yes");
    expect(localStorage.getItem("lv_assist")).toBe("on");
  });

  it("is on when the search says so, and off takes it away", () => {
    const onSetFilter = vi.fn();
    renderAssist(onSetFilter, [{ type: "query", value: "snacks" }, { type: "assist", value: "yes" }]);
    const toggle = screen.getByRole("button", { name: "AI" });
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(toggle);
    expect(onSetFilter).toHaveBeenCalledWith("assist", null);
    expect(localStorage.getItem("lv_assist")).toBe("off");
  });

  it("says what a word was searched with, and its × searches the word alone", () => {
    const onSetFilter = vi.fn();
    renderAssist(onSetFilter, [{ type: "query", value: "snacks" }, { type: "assist", value: "yes" }],
      [{ kind: "also", words: "snacks", label: "popcorn, chips, churros" }]);
    expect(screen.getByLabelText("Searched for").textContent).toContain("snacks: popcorn, chips, churros");
    fireEvent.click(screen.getByRole("button", { name: "Search “snacks” alone" }));
    expect(onSetFilter).toHaveBeenCalledWith("query", '"snacks"');
  });
});

describe("the date buttons", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllEnvs();
  });

  // A Wednesday, before the day has begun in UTC east of it and after it has ended west of it.
  it.each([
    ["Europe/Berlin", "2026-12-15T23:30:00Z"],
    ["America/New_York", "2026-12-17T02:30:00Z"],
  ])("mean the days of the person using them, in %s", (zone, now) => {
    vi.stubEnv("TZ", zone);
    vi.useFakeTimers({ now: new Date(now), toFake: ["Date"] });
    const onSetFilter = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <FilterBar filters={[]} sort="taken_at" dir="desc" onSetFilter={onSetFilter} onSetSort={() => {}}
            onClearAll={() => {}} facets={facets as never} onSaveAsProject={() => {}} isPublic={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByTitle("Filter by date"));
    const days = ["Today", "Yesterday", "This week", "This month", "This year"].map((name) => {
      onSetFilter.mockClear();
      fireEvent.click(screen.getByRole("button", { name }));
      return onSetFilter.mock.calls[0];
    });
    expect(days).toEqual([
      ["date", "2026-12-16,2026-12-16"],
      ["date", "2026-12-15,2026-12-15"],
      ["date", "2026-12-13,2026-12-16"],
      ["date", "2026-12-01,2026-12-16"],
      ["date", "2026-01-01,2026-12-16"],
    ]);
  });
});
