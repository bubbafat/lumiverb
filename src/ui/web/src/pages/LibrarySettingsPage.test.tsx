import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ApiError } from "../api/client";
import LibrarySettingsPage from "./LibrarySettingsPage";

const api = vi.hoisted(() => ({
  listLibraries: vi.fn(),
  getLibraryFilters: vi.fn(),
  addLibraryFilter: vi.fn(),
  deleteLibraryFilter: vi.fn(),
  previewLibraryFilter: vi.fn(),
  getTenantSettings: vi.fn(),
  getCurrentUser: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  ...api,
}));

const usage = {
  assets_in_projects: 2,
  projects: [{ project_id: "prj_1", name: "Customer Video", status: "active", in_trash: false, clips: 2 }],
  other_projects: 0,
};

beforeEach(() => {
  api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Media", root_path: "/m", status: "active", is_public: false, last_scan_at: null,
                                         role: "editor" }]);
  api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role: "editor" });
  api.getLibraryFilters.mockResolvedValue({ includes: [], excludes: [] });
  api.previewLibraryFilter.mockResolvedValue({ matching_asset_count: 5 });
  api.getTenantSettings.mockResolvedValue({ trash_days: 30 });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderPage(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/libraries/lib_1/settings?tab=filters&exclude=Rejects%2F**"]}>
        <Routes>
          <Route path="/libraries/:libraryId/settings" element={<LibrarySettingsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function excludeRejects(client?: QueryClient) {
  renderPage(client);
  const add = await screen.findAllByRole("button", { name: "Add" });
  fireEvent.click(add[add.length - 1]);
  expect(await screen.findByText(/existing clips to the trash, deleted for good after 30 days unless restored, and prevent future ingestion/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
}

describe("LibrarySettingsPage exclude filter that trashes clips", () => {
  it("names the projects that use them and adds the filter only when told to", async () => {
    api.addLibraryFilter.mockImplementation(async (_l: string, _t: string, _p: string, _tm: boolean, remove: boolean) => {
      if (!remove) throw new ApiError(409, "in projects", "in_projects", usage);
      return { filter_id: "f1", type: "exclude", pattern: "Rejects/**", created_at: "2026-10-08T00:00:00Z", trashed_count: 5 };
    });
    await excludeRejects();
    const ask = await screen.findByRole("alertdialog", { name: "Clips in projects" });
    expect(ask.textContent).toMatch(/2 clips that Rejects\/\*\* matches are in projects/);
    expect(within(ask).getByText(/Customer Video: 2 clips/)).toBeTruthy();
    fireEvent.click(within(ask).getByRole("button", { name: "Exclude and move them to the trash" }));
    await waitFor(() => expect(api.addLibraryFilter).toHaveBeenLastCalledWith("lib_1", "exclude", "Rejects/**", true, true));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });

  it("changes nothing when that's cancelled", async () => {
    api.addLibraryFilter.mockRejectedValue(new ApiError(409, "in projects", "in_projects", usage));
    await excludeRejects();
    const ask = await screen.findByRole("alertdialog", { name: "Clips in projects" });
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(api.addLibraryFilter).toHaveBeenCalledTimes(1);
  });
});

describe("LibrarySettingsPage: what a filter change refreshes", () => {
  // What other pages keep, as they key it: anything that may show a clip the exclude trashed. (The library and the
  // libraries list, with a library's cover, are fetched by this page's own sections, so they aren't markers here.)
  const kept = {
    grid: ["unified-query", { library_id: "lib_1" }, "taken", "desc"],
    allGrid: ["unified-query", {}, "taken", "desc"],
    facets: ["filtered-facets", { library_id: "lib_1" }],
    bestMatches: ["best-matches", { library_id: "lib_1", q: "dog" }],
    folders: ["directories", "lib_1", null],
    revision: ["library-revision", "lib_1"],
    clip: ["asset", "ast_1"],
    similar: ["similar", "ast_1", "lib_1"],
    trash: ["trash", "lib_1"],
    allTrash: ["trash", null],
    projects: ["projects"],
    projectClips: ["project-assets", "prj_1"],
  } as const;

  function seeded() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    for (const key of Object.values(kept)) client.setQueryData([...key], []);
    return client;
  }
  const refreshed = (client: QueryClient) =>
    Object.entries(kept)
      .filter(([, key]) => client.getQueryState([...key])?.isInvalidated)
      .map(([name]) => name);
  const filtersFetched = () => api.getLibraryFilters.mock.calls.length;

  it("fetches only the filters again when an include is added: no listing changes until a scan", async () => {
    api.addLibraryFilter.mockResolvedValue({ filter_id: "f1", type: "include", pattern: "Photos/**", created_at: "2026-12-23T00:00:00Z" });
    const client = seeded();
    renderPage(client);
    const [include] = await screen.findAllByPlaceholderText("e.g. **/Proxy/**");
    const before = filtersFetched();
    fireEvent.change(include, { target: { value: "Photos/**" } });
    fireEvent.click((await screen.findAllByRole("button", { name: "Add" }))[0]);
    await waitFor(() => expect(filtersFetched()).toBe(before + 1));
    expect(api.addLibraryFilter).toHaveBeenCalledWith("lib_1", "include", "Photos/**");
    expect(refreshed(client)).toEqual([]);
  });

  it("fetches only the filters again when one is removed", async () => {
    api.getLibraryFilters.mockResolvedValue({
      includes: [{ filter_id: "f1", type: "include", pattern: "Photos/**", created_at: "2026-12-23T00:00:00Z" }],
      excludes: [],
    });
    api.deleteLibraryFilter.mockResolvedValue(undefined);
    const client = seeded();
    renderPage(client);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const before = filtersFetched();
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(filtersFetched()).toBe(before + 1));
    expect(api.deleteLibraryFilter).toHaveBeenCalledWith("lib_1", "f1");
    expect(refreshed(client)).toEqual([]);
  });

  it("refreshes everything that may show the clips when an exclude trashed them", async () => {
    api.addLibraryFilter.mockResolvedValue({ filter_id: "f2", type: "exclude", pattern: "Rejects/**", created_at: "2026-12-23T00:00:00Z", trashed_count: 5 });
    const client = seeded();
    await excludeRejects(client);
    await waitFor(() => expect(refreshed(client)).toEqual(Object.keys(kept)));
  });

  it("does the same when the trashed clips were in projects and that was confirmed", async () => {
    api.addLibraryFilter.mockImplementation(async (_l: string, _t: string, _p: string, trash: boolean, remove: boolean) => {
      if (!remove) throw new ApiError(409, "in projects", "in_projects", usage);
      // As the server: clips are trashed only when that's asked.
      return { filter_id: "f2", type: "exclude", pattern: "Rejects/**", created_at: "2026-12-23T00:00:00Z", trashed_count: trash ? 5 : 0 };
    });
    const client = seeded();
    await excludeRejects(client);
    const ask = await screen.findByRole("alertdialog", { name: "Clips in projects" });
    expect(refreshed(client)).toEqual([]); // nothing changed yet
    fireEvent.click(within(ask).getByRole("button", { name: "Exclude and move them to the trash" }));
    await waitFor(() => expect(refreshed(client)).toEqual(Object.keys(kept)));
  });

  it("fetches only the filters again when the exclude matched nothing", async () => {
    api.addLibraryFilter.mockResolvedValue({ filter_id: "f2", type: "exclude", pattern: "Rejects/**", created_at: "2026-12-23T00:00:00Z", trashed_count: 0 });
    const client = seeded();
    const before = filtersFetched();
    await excludeRejects(client);
    await waitFor(() => expect(filtersFetched()).toBeGreaterThan(before + 1)); // the page's first fetch, then again
    expect(refreshed(client)).toEqual([]);
  });
});

describe("LibrarySettingsPage exclude filter errors", () => {
  it("keeps the typed pattern when adding fails", async () => {
    api.previewLibraryFilter.mockResolvedValue({ matching_asset_count: 0 });
    api.addLibraryFilter.mockRejectedValue(new ApiError(400, "Invalid pattern", "bad_pattern"));
    renderPage();
    const add = await screen.findAllByRole("button", { name: "Add" });
    fireEvent.click(add[add.length - 1]);
    expect(await screen.findByText("Invalid pattern")).toBeTruthy();
    const inputs = screen.getAllByRole("textbox") as HTMLInputElement[];
    expect(inputs.some((i) => i.value === "Rejects/**")).toBe(true);
  });
});

describe("LibrarySettingsPage for someone who doesn't edit the library", () => {
  it("shows a viewer no path filters, and doesn't ask for them", async () => {
    // try.lumiverb.io, 10-21: a viewer saw Path Filters' error and an Add they couldn't use.
    api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Media", root_path: "/m", status: "active",
                                           is_public: false, last_scan_at: null, role: "viewer" }]);
    api.getCurrentUser.mockResolvedValue({ email: "ana@b.c", role: "viewer" });
    renderPage();
    expect(await screen.findByText("Media")).toBeTruthy();
    expect(screen.queryByText("Path Filters")).toBeNull();
    expect(screen.queryAllByRole("button")).toHaveLength(0); // nothing to change
    expect(screen.queryAllByRole("textbox")).toHaveLength(0);
    expect(api.getLibraryFilters).not.toHaveBeenCalled();
  });

  it("shows the demo's viewer the page, and no error", async () => {
    api.listLibraries.mockResolvedValue([{ library_id: "lib_1", name: "Beach", root_path: "/b", status: "active",
                                           is_public: false, last_scan_at: null, role: "viewer" }]);
    api.getCurrentUser.mockResolvedValue({ email: "demo@b.c", role: "viewer", demo: true });
    renderPage();
    expect(await screen.findByText("Beach")).toBeTruthy();
    await waitFor(() => expect(api.getCurrentUser).toHaveBeenCalled());
    expect(screen.queryByText("Path Filters")).toBeNull();
    expect(screen.queryByText("Not Found")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryAllByRole("button")).toHaveLength(0); // nothing to change
  });
});
