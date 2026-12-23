import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";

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
vi.mock("../lib/useCanEdit", () => ({ useCanEdit: () => true, useIsDemo: () => false, useCanEditClips: () => true }));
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
  it("says why a delete was refused, and keeps the search", async () => {
    vi.mocked(deleteSavedView).mockRejectedValue(new ApiError(500, "The database didn't answer"));
    await openMenu();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't delete it: The database didn't answer");
    expect(screen.getByRole("link", { name: /Beach days/ })).toBeTruthy();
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
    vi.mocked(deleteSavedView).mockRejectedValue(new ApiError(404, "View not found"));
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
    fireEvent.keyDown(box, { key: "Enter" });
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Couldn't reach Lumiverb, so it wasn't renamed. Try again.");
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("link", { name: /Beach days/ })).toBeTruthy();
  });
});
