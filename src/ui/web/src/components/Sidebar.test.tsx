import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../api/client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api/client")>();
  return {
    ...real,
    getApiKey: () => "token",
    listLibraries: vi.fn(async () => []),
    listSavedViews: vi.fn(),
    deleteSavedView: vi.fn(),
    updateSavedView: vi.fn(),
  };
});
vi.mock("../lib/useCanEdit", () => ({ useIsDemo: () => false, useCanEditClips: () => true }));
vi.mock("../lib/useShowsProjects", () => ({ useShowsProjects: () => true }));
vi.mock("../lib/useClipActions", () => ({ useClipActions: () => ({}) }));
vi.mock("./DirectoryTree", () => ({ DirectoryTree: () => null }));

import { ApiError, deleteSavedView, listSavedViews, updateSavedView } from "../api/client";
import { Sidebar } from "./Sidebar";

const beach = { view_id: "v1", name: "Beach days", query_params: "q=beach", icon: null, position: 0,
  created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z" };

beforeEach(() => {
  vi.mocked(listSavedViews).mockResolvedValue({ items: [beach] });
});

afterEach(() => {
  cleanup();
  vi.mocked(listSavedViews).mockReset();
  vi.mocked(deleteSavedView).mockReset();
  vi.mocked(updateSavedView).mockReset();
});

async function openMenu() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <Sidebar collapsed={false} onToggleCollapsed={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Rename or delete Beach days" }));
}

async function startRename() {
  await openMenu();
  fireEvent.click(screen.getByRole("button", { name: "Rename" }));
  return screen.getByRole("textbox", { name: "New name for Beach days" }) as HTMLInputElement;
}

describe("Sidebar's saved searches", () => {
  it("names each search's link when the sidebar is narrow and shows no words", async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <Sidebar collapsed onToggleCollapsed={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("link", { name: "Beach days" })).toBeTruthy();
  });

  it("opens a library's search on that library's page, and marks the one that's open", async () => {
    vi.mocked(listSavedViews).mockResolvedValue({ items: [
      { ...beach, query_params: "f=library%3Alib_1&f=path%3ATrips&f=media%3Aimage" },
      { ...beach, view_id: "v2", name: "Everywhere", query_params: "f=media%3Aimage" },
    ] });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        {/* As the page writes it itself, with a photo open. */}
        <MemoryRouter initialEntries={["/libraries/lib_1/browse?f=media:image&path=Trips&asset=ast_1"]}>
          <Routes>
            <Route path="/libraries/:libraryId/browse" element={<Sidebar collapsed={false} onToggleCollapsed={() => {}} />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const link = await screen.findByRole("link", { name: "Beach days" });
    expect(link.getAttribute("href")).toBe("/libraries/lib_1/browse?f=media%3Aimage&path=Trips");
    expect(link.className).toContain("bg-indigo");
    expect(screen.getByRole("link", { name: "Everywhere" }).className).not.toContain("bg-indigo");
  });

  it("says why a delete was refused, and keeps the search", async () => {
    vi.mocked(deleteSavedView).mockRejectedValue(new ApiError(500, "The database didn't answer"));
    await openMenu();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't delete it: The database didn't answer");
    expect(screen.getByRole("link", { name: "Beach days" })).toBeTruthy();
    expect(listSavedViews).toHaveBeenCalledTimes(1); // not asked again: nothing changed
  });

  it("says when Lumiverb couldn't be reached, so nothing was deleted", async () => {
    vi.mocked(deleteSavedView).mockRejectedValue(new TypeError("Failed to fetch"));
    await openMenu();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Couldn't reach Lumiverb, so it wasn't deleted. Try again.");
  });

  it("takes a search already deleted elsewhere off the list, with nothing to say", async () => {
    vi.mocked(deleteSavedView).mockRejectedValue(new ApiError(404, "View not found", "not_found"));
    await openMenu();
    vi.mocked(listSavedViews).mockResolvedValue({ items: [] });
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByRole("link", { name: /Beach days/ })).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps the rename box and the name typed when a rename fails, and says why until the name changes", async () => {
    vi.mocked(updateSavedView).mockRejectedValueOnce(new ApiError(500, "The database didn't answer"));
    const box = await startRename();
    fireEvent.change(box, { target: { value: "Beach, 2026" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't rename it: The database didn't answer");
    expect(box.isConnected && box.value).toBe("Beach, 2026");
    fireEvent.change(box, { target: { value: "Beach 2026" } });
    expect(screen.queryByRole("alert")).toBeNull();
    vi.mocked(updateSavedView).mockResolvedValueOnce({ ...beach, name: "Beach 2026" });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "New name for Beach days" })).toBeNull());
    expect(updateSavedView).toHaveBeenLastCalledWith("v1", { name: "Beach 2026" });
  });

  it("sends a rename once when Enter is followed by the box losing focus", async () => {
    let answer!: (v: typeof beach) => void;
    vi.mocked(updateSavedView).mockReturnValue(new Promise((r) => { answer = r; }));
    const box = await startRename();
    fireEvent.change(box, { target: { value: "Beach 2026" } });
    fireEvent.keyDown(box, { key: "Enter" });
    fireEvent.blur(box);
    answer({ ...beach, name: "Beach 2026" });
    await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
    expect(updateSavedView).toHaveBeenCalledTimes(1);
  });

  it("drops the message when the rename is left with Escape", async () => {
    vi.mocked(updateSavedView).mockRejectedValue(new TypeError("Load failed"));
    const box = await startRename();
    fireEvent.change(box, { target: { value: "Beach 2026" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Couldn't reach Lumiverb, so it wasn't renamed. Try again.");
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("link", { name: /Beach days/ })).toBeTruthy();
  });

  it("says the status when a proxy's error page has no reason to give", async () => {
    vi.mocked(deleteSavedView).mockRejectedValue(new ApiError(502, ""));
    await openMenu();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't delete it: the server answered 502. Try again.");
  });

  it("counts a 404 that isn't Lumiverb's own as a failure, not as already deleted", async () => {
    vi.mocked(deleteSavedView).mockRejectedValue(new ApiError(404, "")); // a proxy's page: no code
    await openMenu();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't delete it: the server answered 404. Try again.");
    expect(listSavedViews).toHaveBeenCalledTimes(1);
  });

  it("closes the rename of a search already deleted elsewhere and takes it off the list", async () => {
    vi.mocked(updateSavedView).mockRejectedValue(new ApiError(404, "View not found", "not_found"));
    const box = await startRename();
    vi.mocked(listSavedViews).mockResolvedValue({ items: [] });
    fireEvent.change(box, { target: { value: "Beach 2026" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
    await waitFor(() => expect(screen.queryByRole("link", { name: /Beach days/ })).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("doesn't send the name again when the box loses focus after a failed rename, and keeps saying why", async () => {
    vi.mocked(updateSavedView).mockRejectedValue(new ApiError(500, "The database didn't answer"));
    const box = await startRename();
    fireEvent.change(box, { target: { value: "Beach 2026" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await screen.findByRole("alert");
    fireEvent.blur(box);
    await new Promise((r) => setTimeout(r, 20));
    expect(updateSavedView).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("alert").textContent).toBe("Couldn't rename it: The database didn't answer");
  });

  it("sends nothing when the name wasn't changed", async () => {
    const box = await startRename();
    fireEvent.keyDown(box, { key: "Enter" });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(updateSavedView).not.toHaveBeenCalled();
  });

  it("says nothing when a rename left with Escape then fails", async () => {
    let refuse!: (e: Error) => void;
    vi.mocked(updateSavedView).mockReturnValue(new Promise((_, r) => { refuse = r; }));
    const box = await startRename();
    fireEvent.change(box, { target: { value: "Beach 2026" } });
    fireEvent.keyDown(box, { key: "Enter" });
    fireEvent.keyDown(box, { key: "Escape" });
    refuse(new ApiError(500, "The database didn't answer"));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("leaves another search's rename open when an earlier rename finishes", async () => {
    const dogs = { ...beach, view_id: "v2", name: "Dogs", query_params: "q=dog", position: 1 };
    vi.mocked(listSavedViews).mockResolvedValue({ items: [beach, dogs] });
    let answer!: (v: typeof beach) => void;
    vi.mocked(updateSavedView).mockReturnValue(new Promise((r) => { answer = r; }));
    const box = await startRename();
    fireEvent.change(box, { target: { value: "Beach 2026" } });
    fireEvent.blur(box); // clicking away saves it
    fireEvent.click(screen.getByRole("button", { name: "Rename or delete Dogs" }));
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    expect(screen.getByRole("textbox", { name: "New name for Dogs" })).toBeTruthy();
    answer({ ...beach, name: "Beach 2026" });
    await waitFor(() => expect(listSavedViews).toHaveBeenCalledTimes(2)); // the list asked for again
    expect(screen.getByRole("textbox", { name: "New name for Dogs" })).toBeTruthy();
  });

  it("says it can't tell when something not Lumiverb's answered, and shows the list as it is", async () => {
    vi.mocked(deleteSavedView).mockRejectedValue(new SyntaxError("Unexpected token '<'")); // a sign-in page, say
    await openMenu();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't tell whether it was deleted.");
    await waitFor(() => expect(listSavedViews).toHaveBeenCalledTimes(2));
  });
});

describe("Sidebar's Favorites", () => {
  it.each([["/browse?f=favorite:yes", true], ["/browse?f=media%3Avideo&f=favorite%3Ayes", true], ["/browse", false],
    ["/libraries/lib_1/browse?f=favorite:yes", false]])("on %s: shown as the page they're on: %s", async (at, current) => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={[at]}>
          <Sidebar collapsed={false} onToggleCollapsed={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const link = screen.getByRole("link", { name: "Favorites" });
    expect(link.getAttribute("href")).toBe("/browse?f=favorite:yes");
    expect(link.className.includes("text-indigo-200")).toBe(current);
  });
});
