import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import { ApiError } from "../api/client";
import ProjectDetailPage from "./ProjectDetailPage";

const api = vi.hoisted(() => ({
  getProject: vi.fn(),
  listProjectAssets: vi.fn(),
  trashProject: vi.fn(),
  restoreProjectClips: vi.fn(),
  removeAssetsFromProject: vi.fn(),
  updateProject: vi.fn(),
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

// jsdom has no layout: give every element a size and a ResizeObserver that
// reports it, so the grid can measure itself the way a browser would.
const baseProject = {
  project_id: "prj_1",
  name: "Test",
  description: null,
  cover_asset_id: null,
  owner_user_id: "usr_1",
  visibility: "private",
  ownership: "own",
  sort_order: "manual",
  asset_count: 2,
  created_at: "2026-10-07T00:00:00Z",
  updated_at: "2026-10-07T00:00:00Z",
  status: "active",
  };

/** The grid's width the observer reports: wider than 700 lays rows out by their pictures' shapes, narrower in fixed
 * columns. */
let gridWidth = 800;
class FakeResizeObserver {
  constructor(private cb: ResizeObserverCallback) {}
  observe(target: Element) {
    this.cb(
      [{ target, contentRect: { width: gridWidth, height: 800 } } as unknown as ResizeObserverEntry],
      this as unknown as ResizeObserver,
    );
  }
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  gridWidth = 800;
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(800);
  api.trashProject.mockResolvedValue(undefined);
  api.restoreProjectClips.mockResolvedValue({ restored: 1, missing: 0 });
  api.updateProject.mockReset(); // each test reads the calls it made
  api.updateProject.mockImplementation(async (_id: string, body: Record<string, unknown>) => ({ ...baseProject, ...body }));
  api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role: "editor" });
  api.getProject.mockResolvedValue(baseProject);
  api.listProjectAssets.mockResolvedValue({
    items: ["camA.mov", "camB.mov"].map((name, i) => ({
      asset_id: `ast_${i}`,
      rel_path: `videos/${name}`,
      file_size: 1000,
      media_type: "video",
      width: 1920,
      height: 1080,
      taken_at: "2026-04-09T12:00:00Z",
      status: "described",
      duration_sec: 8,
      camera_make: null,
      camera_model: null,
    })),
    next_cursor: null,
    sort_order: "manual",
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function LocationProbe() {
  const location = useLocation();
  const state = location.state as { justTrashed?: { name: string }; madePrivate?: string } | null;
  return (
    <div>
      Projects list; trashed: {state?.justTrashed?.name ?? "none"}
      {state?.madePrivate && `; made private: ${state.madePrivate}`}
    </div>
  );
}

function withProject(overrides: Record<string, unknown>) {
  api.getProject.mockImplementation(async () => ({ ...baseProject, ...overrides }));
}

/** What scrolls the page, in the last renderPage. */
let scroller: HTMLElement;
function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  scroller = document.createElement("div");
  return render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={scroller}>
        <MemoryRouter initialEntries={["/projects/prj_1"]}>
          <Routes>
            <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
            <Route path="/projects" element={<LocationProbe />} />
          </Routes>
        </MemoryRouter>
      </ScrollContainerContext.Provider>
    </QueryClientProvider>,
  );
}

describe("ProjectDetailPage", () => {
  it("shows the clips when the project loads after the first render", async () => {
    // A cold load renders "Loading..." first, so the grid mounts later.
    renderPage();
    expect(await screen.findByAltText("camA.mov")).toBeTruthy();
    expect(screen.getByAltText("camB.mov")).toBeTruthy();
  });

  it("lets the header wrap so the buttons fit on a phone", async () => {
    renderPage();
    const exportButton = await screen.findByRole("button", { name: "Export options" });
    const header = exportButton.closest(".border-b") as HTMLElement;
    expect(header.className.split(/\s+/)).toContain("flex-wrap");
  });

  it("says how many clips are in the trash and restores them", async () => {
    withProject({ trashed_asset_count: 2, missing_asset_count: 1 });
    renderPage();
    const banner = await screen.findByRole("status");
    expect(banner.textContent).toMatch(/2 clips are in the trash/);
    expect(banner.textContent).toMatch(/1 clip is missing from disk/);
    fireEvent.click(screen.getByRole("button", { name: "Restore them" }));
    await waitFor(() => expect(api.restoreProjectClips).toHaveBeenCalledWith("prj_1"));
  });

  it("says it, not them, for one clip", async () => {
    withProject({ trashed_asset_count: 1 });
    renderPage();
    expect((await screen.findByRole("status")).textContent).toMatch(/1 clip is in the trash/);
    expect(screen.getByRole("button", { name: "Restore it" })).toBeTruthy();
  });

  it("shows no banner when nothing is in the trash", async () => {
    renderPage();
    await screen.findByAltText("camA.mov");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("moves the project to the trash from settings and offers an undo on the list", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
    await waitFor(() => expect(api.trashProject).toHaveBeenCalledWith("prj_1"));
    expect(await screen.findByText("Projects list; trashed: Test")).toBeTruthy();
  });

  it("says when clips are only missing from disk, with nothing to restore", async () => {
    withProject({ missing_asset_count: 2 });
    renderPage();
    expect((await screen.findByRole("status")).textContent).toMatch(/2 clips are missing from disk/);
    expect(screen.queryByRole("button", { name: /^Restore/ })).toBeNull();
  });

  it("says when clips went with a library in the trash, and that restoring it brings them back", async () => {
    withProject({ library_trashed_asset_count: 1 });
    renderPage();
    expect((await screen.findByRole("status")).textContent).toMatch(
      /1 clip is in a library in the trash, and comes back if the library is restored/,
    );
  });

  it("says when clips are archived, and where to find them", async () => {
    withProject({ archived_asset_count: 3 });
    renderPage();
    const status = await screen.findByRole("status");
    expect(status.textContent).toMatch(/3 clips are archived, so they aren't shown or exported/);
    expect(within(status).getByRole("link", { name: "Go to Archive" }).getAttribute("href")).toBe("/archive?kind=by_hand");
    expect(screen.queryByRole("button", { name: /^Restore/ })).toBeNull();
  });

  it("offers move to trash on an older project with no owner to an account admin only", async () => {
    // Nobody owns one from before ownership: the server lets an account admin change it, and nobody else.
    withProject({ ownership: "shared", owner_user_id: null });
    renderPage();
    await screen.findByAltText("camA.mov");
    expect(screen.queryByRole("button", { name: "Settings" })).toBeNull();
    cleanup();
    api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role: "admin" });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    expect(await screen.findByRole("button", { name: "Move to trash" })).toBeTruthy();
  });
});

describe("someone else's project", () => {
  function open(role: string, visibility: string) {
    withProject({ ownership: "shared", owner_user_id: "usr_2", visibility });
    api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role });
    renderPage();
  }
  const select = async (n: number) => {
    await screen.findByText("camA.mov");
    for (const box of screen.getAllByRole("checkbox", { name: "Select" }).slice(0, n)) fireEvent.click(box);
  };

  it("offers an editor nothing that would be refused", async () => {
    open("editor", "public");
    await select(1);
    expect(await screen.findByRole("button", { name: "Add to project" })).toBeTruthy();
    for (const name of ["Settings", "Make private", "Remove from project"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
  });

  it("lets a viewer look and rate, and nothing else", async () => {
    withProject({ ownership: "shared", owner_user_id: "usr_2", visibility: "shared", trashed_asset_count: 2 });
    api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role: "viewer" });
    renderPage();
    await select(1);
    expect(await screen.findByText("1 selected")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Link to this project" })).toBeTruthy();
    for (const name of [/Export/, "Settings", "Visits", "Make private", "Add to project", "Remove from project",
      "Restore them"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
  });

  it("lets an admin make it private, saying first what that does, and goes to the list", async () => {
    open("admin", "public");
    fireEvent.click(await screen.findByRole("button", { name: "Make private" }));
    expect(screen.queryByRole("button", { name: "Settings" })).toBeNull(); // the rest of it is its owner's
    const box = within(screen.getByRole("dialog", { name: "Make “Test” private?" }));
    expect(box.getByText("Its public page closes. Only its owner will be able to open it, not you.")).toBeTruthy();
    expect(api.updateProject).not.toHaveBeenCalled();
    fireEvent.click(box.getByRole("button", { name: "Make private" }));
    expect(await screen.findByText(/Projects list; .*made private: Test/)).toBeTruthy();
    expect(api.updateProject.mock.calls).toEqual([["prj_1", { visibility: "private" }]]); // nothing else: a 403
  });

  it("says why it couldn't, and stays", async () => {
    api.updateProject.mockRejectedValue(new ApiError(403, "Only the project owner can perform this action"));
    open("admin", "shared");
    fireEvent.click(await screen.findByRole("button", { name: "Make private" }));
    const box = within(screen.getByRole("dialog"));
    expect(box.getByText("Only its owner will be able to open it, not you.")).toBeTruthy(); // it had no public page
    fireEvent.click(box.getByRole("button", { name: "Make private" }));
    expect((await box.findByRole("alert")).textContent).toBe(
      "Couldn't make it private: Only the project owner can perform this action");
    fireEvent.click(box.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("asks an admin before taking photos out, as only its owner can put them back", async () => {
    api.removeAssetsFromProject.mockReset();
    api.removeAssetsFromProject.mockResolvedValue({ removed: 2 });
    open("admin", "shared");
    await select(2);
    fireEvent.click(await screen.findByRole("button", { name: "Remove from project" }));
    const box = within(screen.getByRole("dialog", { name: "Remove these 2 from “Test”?" }));
    expect(box.getByText("Only its owner can put them back.")).toBeTruthy();
    expect(api.removeAssetsFromProject).not.toHaveBeenCalled();
    fireEvent.click(box.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(api.removeAssetsFromProject).toHaveBeenCalledWith("prj_1", ["ast_0", "ast_1"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("ProjectDetailPage visibility", () => {
  async function openSettingsAs(role: string) {
    api.getCurrentUser.mockResolvedValue({ email: "a@b.c", role });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    return screen.getByLabelText("Visibility") as HTMLSelectElement;
  }

  it("offers an editor no way to make a project public", async () => {
    const select = await openSettingsAs("editor");
    expect(await screen.findByText("Only an admin can make a project public.")).toBeTruthy(); // the role is known
    expect(within(select).queryByRole("option", { name: /Public/ })).toBeNull();
    expect(within(select).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["private", "shared"]);
  });

  it("lets an admin make a project public", async () => {
    const select = await openSettingsAs("admin");
    const option = (await within(select).findByRole("option", { name: /Public/ })) as HTMLOptionElement;
    expect(option.disabled).toBe(false);
    expect(screen.queryByText(/Only an admin can make a project public/)).toBeNull();
    fireEvent.change(select, { target: { value: "public" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.updateProject).toHaveBeenCalled());
    expect(api.updateProject.mock.calls[0][1]).toMatchObject({ visibility: "public" });
  });

  it("lets an editor take their public project down, but not put it back up", async () => {
    withProject({ visibility: "public" });
    const select = await openSettingsAs("editor");
    expect(await screen.findByText(/so you can't make it public again once you change this/)).toBeTruthy();
    const option = within(select).getByRole("option", { name: /Public/ }) as HTMLOptionElement;
    expect(option.disabled).toBe(true); // shown, as it's the project's now, but not choosable
    expect(select.value).toBe("public");
    fireEvent.change(select, { target: { value: "private" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.updateProject).toHaveBeenCalled());
    expect(api.updateProject.mock.calls[0][1]).toMatchObject({ visibility: "private" });
  });

  it("leaves visibility out when an editor saves other settings of a public project", async () => {
    // The API refuses "public" from an editor even unchanged, so a rename mustn't send it.
    withProject({ visibility: "public" });
    await openSettingsAs("editor");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Renamed" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.updateProject).toHaveBeenCalled());
    const body = api.updateProject.mock.calls[0][1];
    expect(body).toMatchObject({ name: "Renamed" });
    expect(body).not.toHaveProperty("visibility");
  });
});

/** Two clips taken on different days, as the server sends them in the sort it says: oldest first. */
function clipsOnTwoDays(sort = "manual") {
  api.listProjectAssets.mockResolvedValue({
    items: [["camA.mov", "2026-04-09T12:00:00Z"], ["camB.mov", "2026-05-01T12:00:00Z"]].map(([name, taken], i) => ({
      asset_id: `ast_${i}`, rel_path: `videos/${name}`, file_size: 1000, media_type: "video", width: 1920, height: 1080,
      taken_at: taken, status: "described", duration_sec: 8, camera_make: null, camera_model: null,
    })),
    next_cursor: null,
    sort_order: sort,
  });
}

const before = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
/** The grid's top row (the one placed at 0): pictures, or a header. */
const topRow = (root: HTMLElement) => root.querySelector('[style*="translateY(0px)"]');

/** The page on prj_1, with buttons that move it to prj_2 ("Second") and back while it stays on screen, as Back or
 * Forward does, and one that leaves it for another page. */
function renderTwoProjects() {
  api.getProject.mockImplementation(async (id: string) => ({ ...baseProject, project_id: id, name: id === "prj_2" ? "Second" : "Test" }));
  function Other() {
    const navigate = useNavigate();
    return (
      <>
        <button onClick={() => navigate("/projects/prj_2")}>Other project</button>
        <button onClick={() => navigate("/projects/prj_1")}>First project</button>
        <button onClick={() => navigate("/libraries")}>Libraries</button>
      </>
    );
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ScrollContainerContext.Provider value={document.createElement("div")}>
        <MemoryRouter initialEntries={["/projects/prj_1"]}>
          <Routes>
            <Route path="/projects/:projectId" element={<><ProjectDetailPage /><Other /></>} />
            <Route path="/projects" element={<LocationProbe />} />
            <Route path="/libraries" element={<p>Libraries page</p>} />
          </Routes>
        </MemoryRouter>
      </ScrollContainerContext.Provider>
    </QueryClientProvider>,
  );
  return client;
}

/** On the second project, the settings it opens can be used: nothing from the first project's holds them. */
function secondsSettingsAreFree() {
  expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Second");
  for (const name of ["Save", "Cancel", "Move to trash"]) {
    expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(false);
  }
}

describe("ProjectDetailPage's grid follows its sort", () => {
  it("shows a manual project as one grid in the order it came, with no day headers", async () => {
    clipsOnTwoDays();
    const { container } = renderPage();
    const [a, b] = [await screen.findByAltText("camA.mov"), await screen.findByAltText("camB.mov")];
    expect(before(a, b)).toBe(true);
    expect(topRow(container)?.querySelector("img")).toBeTruthy();  // no blank header above the first row
    expect(screen.queryByText("Thursday, April 9, 2026")).toBeNull();
    expect(screen.queryByText("Friday, May 1, 2026")).toBeNull();
  });

  it("shows a manual project with no blank header on a narrow screen too", async () => {
    gridWidth = 390; // a phone's: fixed columns
    clipsOnTwoDays();
    const { container } = renderPage();
    await screen.findByAltText("camB.mov");
    expect(topRow(container)?.querySelector("img")).toBeTruthy();
  });

  it("shows a project added to over time as one grid too", async () => {
    clipsOnTwoDays("added_at");
    withProject({ sort_order: "added_at" });
    renderPage();
    await screen.findByAltText("camB.mov");
    expect(screen.queryByText("Friday, May 1, 2026")).toBeNull();
  });

  it("shows a project sorted by date taken by day, oldest day first", async () => {
    clipsOnTwoDays("taken_at");
    withProject({ sort_order: "taken_at" });
    const { container } = renderPage();
    const april = await screen.findByText("Thursday, April 9, 2026");
    const may = screen.getByText("Friday, May 1, 2026");
    expect(before(april, may)).toBe(true);
    expect(topRow(container)?.textContent).toBe("Thursday, April 9, 20261"); // the day, and how many
  });

  it("picks a whole day from its header, loading the clips of that day that hadn't come yet", async () => {
    const clip = (id: string, taken: string) => ({
      asset_id: id, rel_path: `${id}.jpg`, file_size: 1, media_type: "image", width: 1600, height: 1200, taken_at: taken,
      status: "described", duration_sec: null, camera_make: null, camera_model: null });
    api.listProjectAssets.mockImplementation(async (_id: string, after?: string) => (after
      ? { items: [clip("c", "2026-05-01T11:00:00Z"), clip("d", "2026-05-02T10:00:00Z")], next_cursor: null, sort_order: "taken_at" }
      : { items: [clip("a", "2026-04-09T10:00:00Z"), clip("b", "2026-05-01T10:00:00Z")], next_cursor: "c1", sort_order: "taken_at" }));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Friday, May 1, 2026" }));
    expect(await screen.findByText("2 selected")).toBeTruthy();
    expect(screen.getByText("Saturday, May 2, 2026")).toBeTruthy(); // the next day's, which isn't picked
    // A day's header goes nowhere from here: it's this project's clips.
    expect(screen.queryByTitle("Browse all photos from this date")).toBeNull();
  });

  it("keeps nothing picked when the page moves to another project", async () => {
    clipsOnTwoDays("taken_at");
    renderTwoProjects();
    fireEvent.click(await screen.findByRole("button", { name: "Friday, May 1, 2026" }));
    expect(screen.getByText("1 selected")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Other project" }));
    await screen.findByRole("heading", { name: "Second" });
    expect(screen.queryByText("1 selected")).toBeNull();
  });

  it("groups the clips by the sort they came in, not a newer one of the project's they haven't come in yet", async () => {
    clipsOnTwoDays("manual");
    withProject({ sort_order: "taken_at" });
    const { container } = renderPage();
    await screen.findByAltText("camB.mov");
    expect(screen.queryByText("Thursday, April 9, 2026")).toBeNull();
    expect(topRow(container)?.querySelector("img")).toBeTruthy();
  });

  it("keeps a save's result to its own project when the page has moved to another meanwhile", async () => {
    const start = api.listProjectAssets.mock.calls.length; // calls from tests before this one stay
    let finish: (saved: unknown) => void = () => {};
    api.updateProject.mockImplementation(() => new Promise((r) => { finish = r; }));
    const client = renderTwoProjects();
    await screen.findByText("camA.mov");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    fireEvent.click(screen.getByRole("button", { name: "Other project" }));
    await screen.findByText("Second");
    await waitFor(() => expect(api.listProjectAssets.mock.calls.slice(start).filter(([id]) => id === "prj_2")).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "Settings" })); // the second project's own
    secondsSettingsAreFree();
    finish({ ...baseProject, sort_order: "taken_at" });
    await waitFor(() => expect(client.getQueryData<{ sort_order: string }>(["project", "prj_1"])?.sort_order).toBe("taken_at"));
    expect(client.getQueryState(["project-assets", "prj_1"])?.isInvalidated).toBe(true); // read again when shown
    await new Promise((r) => setTimeout(r, 20)); // a refetch would have started by now
    expect(api.listProjectAssets.mock.calls.slice(start).filter(([id]) => id === "prj_2")).toHaveLength(1);
    expect(client.getQueryData<{ name: string }>(["project", "prj_2"])?.name).toBe("Second");
    secondsSettingsAreFree(); // still open, and this one's
    expect(api.updateProject).toHaveBeenCalledWith("prj_1", expect.anything());
  });

  it("keeps a failed save's words to its own project when the page has moved to another meanwhile", async () => {
    const start = api.listProjectAssets.mock.calls.length; // calls from tests before this one stay
    let fail: (err: unknown) => void = () => {};
    api.updateProject.mockImplementation(() => new Promise((_r, reject) => { fail = reject; }));
    const client = renderTwoProjects();
    await screen.findByText("camA.mov");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    fireEvent.click(screen.getByRole("button", { name: "Other project" }));
    await screen.findByText("Second");
    await waitFor(() => expect(api.listProjectAssets.mock.calls.slice(start).filter(([id]) => id === "prj_2")).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "Settings" })); // the second project's own: where words would show
    secondsSettingsAreFree();
    fail(new TypeError("Failed to fetch"));
    // Its own project is read again when shown, for the save may have landed; the one shown now is left alone.
    await waitFor(() => expect(client.getQueryState(["project", "prj_1"])?.isInvalidated).toBe(true));
    expect(client.getQueryState(["project-assets", "prj_1"])?.isInvalidated).toBe(true);
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/Couldn't/)).toBeNull(); // "Couldn't reach Lumiverb", had it shown
    expect(client.getQueryState(["project", "prj_2"])?.isInvalidated).toBe(false);
    expect(api.listProjectAssets.mock.calls.slice(start).filter(([id]) => id === "prj_2")).toHaveLength(1);
    secondsSettingsAreFree();
  });

  it("closes the settings opened for one project when the page moves to another", async () => {
    renderTwoProjects();
    await screen.findByText("camA.mov");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Other project" }));
    await screen.findByText("Second");
    expect(screen.queryByLabelText("Name")).toBeNull(); // a Save there would have put "Test" on this one
    expect(api.updateProject).not.toHaveBeenCalled();
  });

  it("closes the settings of the project the page moved to once they're saved", async () => {
    api.updateProject.mockImplementation(async (id: string, body: Record<string, unknown>) => ({ ...baseProject, project_id: id, ...body }));
    renderTwoProjects();
    await screen.findByText("camA.mov");
    fireEvent.click(screen.getByRole("button", { name: "Other project" }));
    await screen.findByText("Second");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Second, renamed" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByLabelText("Name")).toBeNull());
    expect(api.updateProject).toHaveBeenCalledWith("prj_2", expect.objectContaining({ name: "Second, renamed" }));
  });

  it("says why a save failed on the project the page moved to", async () => {
    api.updateProject.mockRejectedValue(new ApiError(500, "The database didn't answer"));
    renderTwoProjects();
    await screen.findByText("camA.mov");
    fireEvent.click(screen.getByRole("button", { name: "Other project" }));
    await screen.findByText("Second");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't save the settings: The database didn't answer");
  });

  it("keeps a project's settings busy while its save is out, after one started on another project too", async () => {
    api.updateProject.mockImplementation(() => new Promise(() => {})); // neither comes back
    renderTwoProjects();
    await screen.findByText("camA.mov");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    fireEvent.click(screen.getByRole("button", { name: "Other project" }));
    await screen.findByText("Second");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.updateProject).toHaveBeenCalledWith("prj_2", expect.anything()));
    fireEvent.click(screen.getByRole("button", { name: "First project" }));
    await screen.findByText("Test");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    for (const name of ["Saving...", "Cancel", "Move to trash"]) {
      expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it("keeps a project's settings busy while its trash is out, after one started on another project too", async () => {
    api.trashProject.mockImplementation(() => new Promise(() => {})); // neither comes back
    renderTwoProjects();
    await screen.findByText("camA.mov");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
    fireEvent.click(screen.getByRole("button", { name: "Other project" }));
    await screen.findByText("Second");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
    await waitFor(() => expect(api.trashProject).toHaveBeenCalledWith("prj_2"));
    fireEvent.click(screen.getByRole("button", { name: "First project" }));
    await screen.findByText("Test");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    for (const name of ["Save", "Cancel", "Move to trash"]) {
      expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
    }
  });

  describe("a trash started on one project that comes back after the page has moved to another", () => {
    async function trashFirstThenMove() {
      const client = renderTwoProjects();
      await screen.findByText("camA.mov");
      fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
      fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
      await waitFor(() => expect(api.trashProject).toHaveBeenCalledWith("prj_1"));
      fireEvent.click(screen.getByRole("button", { name: "Other project" }));
      await screen.findByText("Second");
      fireEvent.click(screen.getByRole("button", { name: "Settings" }));
      secondsSettingsAreFree();
      return client;
    }

    for (const [how, answer] of [
      ["is done", () => Promise.resolve()],
      ["finds it already gone", () => Promise.reject(new ApiError(404, "Project not found", "not_found"))],
    ] as const) {
      it(`stays on the project it moved to when it ${how}`, async () => {
        let settle: () => void = () => {};
        api.trashProject.mockImplementation(() => new Promise<void>((resolve, reject) => {
          settle = () => answer().then(resolve, reject);
        }));
        const client = await trashFirstThenMove();
        settle();
        // Answered: what was kept of the first project goes; the one shown is left alone.
        await waitFor(() => expect(client.getQueryState(["project", "prj_1"])).toBeUndefined());
        expect(client.getQueryState(["project-assets", "prj_1"])).toBeUndefined();
        await new Promise((r) => setTimeout(r, 20));
        expect(screen.queryByText(/Projects list/)).toBeNull();
        expect(screen.queryByText(/Couldn't/)).toBeNull();
        expect(client.getQueryState(["project", "prj_2"])?.isInvalidated).toBe(false);
        secondsSettingsAreFree();
        // Going back to it finds it gone, not the project as it was.
        api.getProject.mockImplementation(async (id: string) => {
          if (id === "prj_1") throw new ApiError(404, "Project not found", "not_found");
          return { ...baseProject, project_id: id, name: "Second" };
        });
        fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
        fireEvent.click(screen.getByRole("button", { name: "First project" }));
        expect(await screen.findByText("Project not found")).toBeTruthy();
        expect(screen.queryByRole("button", { name: "Settings" })).toBeNull();
      });
    }

    it("leaves the page where it went when the project page has gone", async () => {
      let settle: () => void = () => {};
      api.trashProject.mockImplementation(() => new Promise<void>((resolve) => { settle = resolve; }));
      renderTwoProjects();
      await screen.findByText("camA.mov");
      fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
      fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
      await waitFor(() => expect(api.trashProject).toHaveBeenCalledWith("prj_1"));
      fireEvent.click(screen.getByRole("button", { name: "Libraries" }));
      await screen.findByText("Libraries page");
      settle();
      await new Promise((r) => setTimeout(r, 20));
      expect(screen.getByText("Libraries page")).toBeTruthy();
      expect(screen.queryByText(/Projects list/)).toBeNull();
    });

    it("keeps its words to its own project when it fails", async () => {
      let fail: (err: unknown) => void = () => {};
      api.trashProject.mockImplementation(() => new Promise((_r, reject) => { fail = reject; }));
      const client = await trashFirstThenMove();
      fail(new ApiError(500, "The database didn't answer"));
      await waitFor(() => expect(client.getQueryState(["project", "prj_1"])?.isInvalidated).toBe(true));
      await new Promise((r) => setTimeout(r, 20));
      expect(screen.queryByText(/Couldn't/)).toBeNull();
      expect(client.getQueryState(["project", "prj_2"])?.isInvalidated).toBe(false);
      secondsSettingsAreFree();
    });
  });

  it("keeps the saved project when a read of it that started before the save comes back after", async () => {
    let late: (project: unknown) => void = () => {};
    let reads = 0;
    api.getProject.mockImplementation(() => (++reads === 1
      ? Promise.resolve(baseProject)
      : new Promise((r) => { late = r; })));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ScrollContainerContext.Provider value={document.createElement("div")}>
          <MemoryRouter initialEntries={["/projects/prj_1"]}>
            <Routes>
              <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
            </Routes>
          </MemoryRouter>
        </ScrollContainerContext.Provider>
      </QueryClientProvider>,
    );
    await screen.findByText("camA.mov");
    void client.refetchQueries({ queryKey: ["project", "prj_1"] }); // a read on its way, from before the save
    await waitFor(() => expect(reads).toBe(2));
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(client.getQueryData<{ sort_order: string }>(["project", "prj_1"])?.sort_order).toBe("taken_at"));
    late(baseProject); // it read the project before the save: the old sort
    await new Promise((r) => setTimeout(r, 20));
    expect(client.getQueryData<{ sort_order: string }>(["project", "prj_1"])?.sort_order).toBe("taken_at");
  });
});

describe("ProjectDetailPage's sort", () => {
  // The project's sort as the server holds it: a save changes it, and its clips come in it.
  let held = "manual";
  beforeEach(() => {
    held = "manual";
    api.getProject.mockImplementation(async () => ({ ...baseProject, sort_order: held }));
    api.updateProject.mockImplementation(async (_id: string, body: Record<string, unknown>) => {
      if (typeof body.sort_order === "string") held = body.sort_order;
      return { ...baseProject, ...body, sort_order: held };
    });
    const clips = api.listProjectAssets.getMockImplementation() as (...a: unknown[]) => Promise<object>;
    clipsIn = async (sort: string) => ({ ...(await clips("prj_1")), sort_order: sort });
    api.listProjectAssets.mockImplementation(async () => clipsIn(held));
  });
  /** The clips as the server sends them in a sort. */
  let clipsIn: (sort: string) => Promise<object>;

  async function saveSettings(change: () => void) {
    renderPage();
    await screen.findByText("camA.mov");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    change();
    const asked = api.listProjectAssets.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByLabelText("Sort order")).toBeNull()); // closed: saved
    return asked;
  }

  it("fetches the clips again in the new sort", async () => {
    const asked = await saveSettings(() =>
      fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } }));
    expect(api.updateProject.mock.calls[0][1]).toMatchObject({ sort_order: "taken_at" });
    await waitFor(() => expect(api.listProjectAssets.mock.calls.length).toBeGreaterThan(asked));
  });

  it("shows the new sort once its clips come in it, without fetching the saved project again", async () => {
    const projectAsked = api.getProject.mock.calls.length;
    await saveSettings(() =>
      fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } }));
    expect(await screen.findByText("Thursday, April 9, 2026")).toBeTruthy();
    expect(api.getProject.mock.calls.length).toBe(projectAsked + 1); // the page's first load only
  });

  it("keeps nothing picked once its clips come in another sort", async () => {
    await saveSettings(() => {
      fireEvent.click(screen.getAllByRole("checkbox")[0]);
      expect(screen.getByText("1 selected")).toBeTruthy();
      fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } });
    });
    await screen.findByText("Thursday, April 9, 2026");
    expect(screen.queryByText("1 selected")).toBeNull();
  });

  it("shows the saved settings when they're opened again straight after", async () => {
    await saveSettings(() => {
      fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } });
      api.getProject.mockImplementation(() => new Promise(() => {})); // a read from the save on never comes back
    });
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect((screen.getByLabelText("Sort order") as HTMLSelectElement).value).toBe("taken_at");
  });

  it("fetches the clips again on a rename when they came in an older sort than the project's", async () => {
    held = "taken_at"; // changed elsewhere: the project is read in it, its clips came before
    api.listProjectAssets.mockImplementationOnce(async () => clipsIn("manual"));
    const asked = await saveSettings(() =>
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Renamed" } }));
    await waitFor(() => expect(api.listProjectAssets.mock.calls.length).toBe(asked + 1));
    expect(await screen.findByText("Thursday, April 9, 2026")).toBeTruthy();
  });

  it("fetches the clips again when a save lands while they're on their way, in a sort they may not come in", async () => {
    // Save Date taken; while its clips are on their way, save Manual: they may come in Date taken.
    let release: (clips: object) => void = () => {};
    let calls = 0;
    api.listProjectAssets.mockImplementation(() => (++calls === 2
      ? new Promise((r) => { release = r; })
      : clipsIn(held)));
    await saveSettings(() =>
      fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } }));
    await waitFor(() => expect(calls).toBe(2));
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "manual" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls).toBe(3));
    release(await clipsIn("taken_at")); // read before the second save
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText("Thursday, April 9, 2026")).toBeNull();
    expect(screen.getByAltText("camA.mov")).toBeTruthy();
  });

  it("fetches the clips again when a second save straight after puts the sort back", async () => {
    const asked = await saveSettings(() =>
      fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "taken_at" } }));
    await waitFor(() => expect(api.listProjectAssets.mock.calls.length).toBe(asked + 1));
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.change(screen.getByLabelText("Sort order"), { target: { value: "manual" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.listProjectAssets.mock.calls.length).toBe(asked + 2));
  });

  it("leaves the clips as they are when the sort didn't change", async () => {
    const asked = await saveSettings(() =>
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Renamed" } }));
    expect(api.updateProject).toHaveBeenCalled();
    await new Promise((r) => setTimeout(r, 20)); // a refetch would have started by now
    expect(api.listProjectAssets.mock.calls.length).toBe(asked);
  });
});


describe("ProjectDetailPage's visits (ADR-025)", () => {
  const report = {
    since: "2026-10-01", bots: 0, clips: [], sources: [],
    days: [{ day: "2026-10-28", view: { visitors: 3, times: 4 }, open: { visitors: 1, times: 2 },
             play: { visitors: 0, times: 0 }, export: { visitors: 0, times: 0 }, demo: { visitors: 0, times: 0 } }],
    totals: { view: { visitors: 3, times: 4 }, open: { visitors: 1, times: 2 }, play: { visitors: 0, times: 0 },
              export: { visitors: 1, times: 1 }, demo: { visitors: 0, times: 0 } },
  };

  it("are its owner's to open, from the header", async () => {
    withProject({ visibility: "public" });
    api.getProjectVisits.mockResolvedValue(report);
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Visits" }));
    const dialog = await screen.findByRole("dialog", { name: "Visits" });
    await within(dialog).findByText("Page views");
    expect(api.getProjectVisits).toHaveBeenCalledWith("prj_1", 30);
    expect(within(dialog).getByText("Exports")).toBeTruthy();
  });

  it("aren't offered on a project shared with them", async () => {
    withProject({ ownership: "shared", owner_user_id: "usr_2" });
    renderPage();
    await screen.findByRole("button", { name: "Export options" });
    expect(screen.queryByRole("button", { name: "Visits" })).toBeNull();
  });
});

describe("ProjectDetailPage's changes that fail", () => {
  async function openSettings() {
    renderPage();
    await screen.findByText("camA.mov");
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
  }

  it("says the server's reason when saving the settings is refused, and keeps them open", async () => {
    api.updateProject.mockRejectedValue(new ApiError(403, "Only an admin can make a project public"));
    await openSettings();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Couldn't save the settings: Only an admin can make a project public");
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
  });

  it("says Lumiverb wasn't reached, not the browser's words, and what the server answered when it gave no reason", async () => {
    api.updateProject.mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new ApiError(502, ""));
    await openSettings();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't reach Lumiverb. Try again.");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe(
      "Couldn't save the settings: the server answered 502. Try again."));
  });

  it("says why moving it to the trash failed, and stays on the project", async () => {
    api.trashProject.mockRejectedValue(new ApiError(500, "The database didn't answer"));
    await openSettings();
    fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Couldn't move it to the trash: The database didn't answer");
    expect(screen.queryByText(/Projects list/)).toBeNull();
  });

  it("says why restoring its clips from the trash failed", async () => {
    withProject({ trashed_asset_count: 2 });
    api.restoreProjectClips.mockRejectedValue(new TypeError("Load failed"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Restore them" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't reach Lumiverb. Try again.");
  });

  it("fetches the project again when it can't tell whether a change happened", async () => {
    withProject({ trashed_asset_count: 2 });
    api.restoreProjectClips.mockRejectedValue(new SyntaxError("Unexpected token '<'"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Restore them" }));
    const asked = api.getProject.mock.calls.length;
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Couldn't tell whether that worked. Check before trying again.");
    await waitFor(() => expect(api.getProject.mock.calls.length).toBeGreaterThan(asked));
  });

  it("says why removing clips failed while they're the ones selected, and not when they're chosen again later", async () => {
    api.removeAssetsFromProject.mockRejectedValue(new ApiError(500, "The database didn't answer"));
    renderPage();
    await screen.findByText("camA.mov");
    const box = (n: number) => screen.getAllByRole("checkbox", { name: "Select" })[n];
    fireEvent.click(box(0));
    fireEvent.click(await screen.findByRole("button", { name: "Remove from project" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't remove it: The database didn't answer");
    expect(api.removeAssetsFromProject).toHaveBeenCalledWith("prj_1", ["ast_0"]);
    // Another clip of as many: not the clips it was about.
    fireEvent.click(box(0));
    fireEvent.click(box(1));
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(box(1));
    fireEvent.click(box(0));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("fetches the project and its clips again after any failure: a change can go through and its answer be lost", async () => {
    api.removeAssetsFromProject.mockRejectedValue(new TypeError("Load failed"));
    renderPage();
    await screen.findByText("camA.mov");
    const project = api.getProject.mock.calls.length, clips = api.listProjectAssets.mock.calls.length;
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Select" })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Remove from project" }));
    await screen.findByRole("alert");
    await waitFor(() => {
      expect(api.getProject.mock.calls.length).toBeGreaterThan(project);
      expect(api.listProjectAssets.mock.calls.length).toBeGreaterThan(clips);
    });
  });

  it("fetches the project again after a refused save too", async () => {
    api.updateProject.mockRejectedValue(new ApiError(409, "A project by that name exists"));
    await openSettings();
    const asked = api.getProject.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByRole("alert");
    await waitFor(() => expect(api.getProject.mock.calls.length).toBeGreaterThan(asked));
  });

  it("goes to the list, as moved, when the project is already gone from here", async () => {
    api.trashProject.mockRejectedValue(new ApiError(404, "Project not found", "not_found"));
    await openSettings();
    fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
    expect(await screen.findByText("Projects list; trashed: Test")).toBeTruthy();
  });

  it("keeps the settings open while a change is on its way, so it can say how it went", async () => {
    let refuse!: (e: Error) => void;
    api.updateProject.mockReturnValue(new Promise((_r, j) => { refuse = j; }));
    await openSettings();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const cancel = screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement;
    await waitFor(() => expect(cancel.disabled).toBe(true)); // once the save is shown as on its way
    expect((screen.getByRole("button", { name: "Move to trash" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByText("Project settings").closest(".fixed")!); // the backdrop
    expect(screen.getByText("Project settings")).toBeTruthy();
    refuse(new ApiError(500, "The database didn't answer"));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't save the settings: The database didn't answer");
  });

  it("clears an earlier failure as another try starts", async () => {
    api.updateProject.mockRejectedValue(new ApiError(500, "The database didn't answer"));
    api.trashProject.mockReturnValue(new Promise(() => {}));
    await openSettings();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("clears a failed save's message as the save is tried again", async () => {
    api.updateProject.mockRejectedValueOnce(new ApiError(500, "The database didn't answer"))
      .mockReturnValueOnce(new Promise(() => {}));
    await openSettings();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("says them for the clips it was asked to restore, though fewer are left", async () => {
    api.getProject.mockResolvedValueOnce({ ...baseProject, trashed_asset_count: 2 })
      .mockResolvedValue({ ...baseProject, trashed_asset_count: 1 });
    api.restoreProjectClips.mockRejectedValue(new ApiError(500, "One of them is in a library in the trash"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Restore them" }));
    await screen.findByRole("button", { name: "Restore it" }); // fetched again: one left
    expect(screen.getByRole("alert").textContent).toBe("Couldn't restore them: One of them is in a library in the trash");
    expect(screen.getByRole("alert").closest("[role=status]")).toBeNull();
  });
});
