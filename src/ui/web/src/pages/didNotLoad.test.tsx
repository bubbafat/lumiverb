/** What pages say while Lumiverb doesn't answer, as for the few seconds an update takes: that it wasn't reached, never
 * that there's nothing here, and Try again loads them. (Real client and pages; the answers are made up.) */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { CommandPalette } from "../components/CommandPalette";
import { ProjectPicker } from "../components/ProjectPicker";
import { Sidebar } from "../components/Sidebar";
import AdminPage from "./AdminPage";
import ArchivePage from "./ArchivePage";
import BrowsePage from "./BrowsePage";
import DismissedPeoplePage from "./DismissedPeoplePage";
import LibrariesPage from "./LibrariesPage";
import PeoplePage from "./PeoplePage";
import PersonDetailPage from "./PersonDetailPage";
import ProjectDetailPage from "./ProjectDetailPage";
import ProjectsPage from "./ProjectsPage";
import TrashPage from "./TrashPage";
import AllPhotosPage from "./AllPhotosPage";
import DevicesSection from "./settings/DevicesSection";

const NOTHING = /not found|no .* yet|no libraries|no dismissed|no matching|no photos|is empty|nothing (here|in|archived)/i;
const AWAY = /Couldn't reach Lumiverb\./;

const fetchMock = vi.fn();
/** What the server says to each path (the last part that matches), and to everything else. */
let answers: Record<string, () => Response>;
let otherwise: () => Response;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
/** The web server's page, over HTTP/2: no JSON, and no status text. */
const gateway = () => new Response("<html>502 Bad Gateway</html>", { status: 502 });

beforeEach(() => {
  answers = {};
  otherwise = gateway;
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  fetchMock.mockImplementation(async (url: string) => {
    const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
    return (answers[path] ?? otherwise)();
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

function show(element: ReactElement, path = "/", at = "/") {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path={path} element={element} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const EMPTY_PAGE = { items: [], next_cursor: null };

describe("while Lumiverb doesn't answer", () => {
  it.each([
    ["People", <PeoplePage />, "/", "/"],
    ["the dismissed people", <DismissedPeoplePage />, "/", "/"],
    ["a person", <PersonDetailPage />, "/people/:personId", "/people/per_1"],
    ["Projects", <ProjectsPage />, "/", "/"],
    ["a project", <ProjectDetailPage />, "/projects/:projectId", "/projects/prj_1"],
    ["All photos", <AllPhotosPage />, "/", "/"],
    ["the favorites", <AllPhotosPage />, "/", "/?f=favorite:yes"],
    ["a library", <BrowsePage />, "/libraries/:libraryId/browse", "/libraries/lib_1/browse"],
    ["Manage libraries", <LibrariesPage />, "/", "/"],
    ["the trash", <TrashPage />, "/", "/"],
    ["the archive", <ArchivePage />, "/", "/"],
    ["Admin", <AdminPage />, "/", "/"],
    ["the sidebar", <Sidebar collapsed={false} onToggleCollapsed={() => {}} />, "/", "/"],
    ["the library search", <CommandPalette open onClose={() => {}} />, "/", "/"],
    ["the project picker", <ProjectPicker assetIds={["ast_1"]} onClose={() => {}} />, "/", "/"],
  ])("%s says it wasn't reached, not that there's nothing", async (_name, element, path, at) => {
    const { baseElement } = show(element, path, at);
    await waitFor(() => expect(baseElement.textContent).toMatch(AWAY));
    expect(baseElement.textContent).not.toMatch(NOTHING);
  });

  it("the devices don't say there are none", async () => {
    answers["/me"] = () => json({ email: "a@b.c", role: "admin" });
    const { container } = show(<DevicesSection />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(container.textContent).not.toMatch(NOTHING);
  });
});

describe("Try again", () => {
  const library = { library_id: "lib_1", name: "Footage", is_public: true };
  const person = { person_id: "per_1", display_name: "Ada", face_count: 0 };
  const project = { project_id: "prj_1", name: "Trip", description: null, asset_count: 0, ownership: "own",
                    visibility: "private", sort_order: "manual", status: "active" };
  it.each([
    ["People", <PeoplePage />, "/", "/", { "/people": EMPTY_PAGE, "/faces/clusters": { clusters: [], truncated: false } },
      /No named people yet/],
    ["the dismissed people", <DismissedPeoplePage />, "/", "/", { "/people/dismissed": EMPTY_PAGE }, /No dismissed people/],
    ["a person", <PersonDetailPage />, "/people/:personId", "/people/per_1",
      { "/people/per_1": person, "/people/per_1/faces": EMPTY_PAGE }, /No photos or videos assigned to this person yet/],
    ["a project", <ProjectDetailPage />, "/projects/:projectId", "/projects/prj_1",
      { "/projects/prj_1": project, "/projects/prj_1/assets": { ...EMPTY_PAGE, sort_order: "manual" } }, /This project is empty/],
    ["All photos", <AllPhotosPage />, "/", "/", { "/query": EMPTY_PAGE }, /No photos yet/],
    ["a library", <BrowsePage />, "/libraries/:libraryId/browse", "/libraries/lib_1/browse",
      { "/libraries/lib_1": library, "/query": EMPTY_PAGE }, /Nothing here yet/],
  ])("loads %s once it answers", async (_name, element, path, at, back, says) => {
    const { baseElement } = show(element, path, at);
    await waitFor(() => expect(baseElement.textContent).toMatch(AWAY));
    for (const [p, body] of Object.entries(back)) answers[p] = () => json(body);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(baseElement.textContent).toMatch(says));
    expect(baseElement.textContent).not.toMatch(AWAY);
  });
});

describe("a library's page", () => {
  it("keeps its name and filters when only its clips didn't load, and tries them again", async () => {
    answers["/libraries/lib_1"] = () => json({ library_id: "lib_1", name: "Footage", is_public: true });
    show(<BrowsePage />, "/libraries/:libraryId/browse", "/libraries/lib_1/browse?f=media:video");
    const again = await screen.findByRole("button", { name: "Try again" });
    expect(screen.getByText("Footage")).toBeTruthy();
    expect(screen.getByPlaceholderText("Search ...")).toBeTruthy();
    answers["/query"] = () => json(EMPTY_PAGE);
    fireEvent.click(again);
    expect(await screen.findByText("Nothing matches your filters")).toBeTruthy();
  });
});

describe("what the server itself says", () => {
  const gone = () => json({ error: { code: "not_found", message: "Not found" } }, 404);
  it.each([
    ["person", <PersonDetailPage />, "/people/:personId", "/people/per_1", "Person not found."],
    ["project", <ProjectDetailPage />, "/projects/:projectId", "/projects/prj_1", "Project not found"],
    ["library", <BrowsePage />, "/libraries/:libraryId/browse", "/libraries/lib_1/browse", "Not found"],
  ])("a %s that's gone is still not found", async (_name, element, path, at, says) => {
    otherwise = gone;
    show(element, path, at);
    expect(await screen.findByText(says)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("gives its reason when it has one", async () => {
    otherwise = () => json({ error: { code: "internal", message: "The database didn't answer" } }, 503);
    show(<DismissedPeoplePage />);
    expect((await screen.findByRole("alert")).textContent)
      .toBe("Couldn't load the dismissed people: The database didn't answer Try again");
  });
});
