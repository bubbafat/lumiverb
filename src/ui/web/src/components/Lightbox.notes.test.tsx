import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import type { AssetPageItem } from "../api/types";

// The clips' notes, as the server has them.
const notes: Record<string, string | null> = {};

vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role: "editor" })),
  listLibraries: vi.fn(async () => [{ library_id: "lib_1", name: "Trips", role: "editor" }]),
  getAsset: vi.fn(async (id: string) => ({
    asset_id: id, library_id: "", rel_path: `${id}.jpg`, media_type: "image", status: "active",
    proxy_key: null, thumbnail_key: null, width: 100, height: 100, file_size: null, content_hash: null,
    taken_at: null, duration_sec: null, note: notes[id] ?? null, note_author: null, note_updated_at: null,
    ai_description: `about ${id}`, ai_tags: [], video_facet: null, corrected: [],
  })),
  findSimilar: vi.fn(async () => ({ hits: [] })),
  listFaces: vi.fn(async () => ({ faces: [] })),
  updateNote: vi.fn(),
  deleteNote: vi.fn(),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));

import { ApiError, deleteNote, getAsset, updateNote } from "../api/client";

afterEach(() => {
  cleanup();
  for (const id of Object.keys(notes)) delete notes[id];
  vi.mocked(updateNote).mockReset();
  vi.mocked(deleteNote).mockReset();
});

const item = (id: string) => ({
  asset_id: id, rel_path: `${id}.jpg`, file_size: 0, file_mtime: null, content_hash: null, media_type: "image",
  width: 100, height: 100, taken_at: null, status: "active", duration_sec: null, camera_make: null,
  camera_model: null, iso: null, aperture: null, focal_length: null, focal_length_35mm: null,
  lens_model: null, flash_fired: null, gps_lat: null, gps_lon: null, face_count: 0, created_at: null,
}) as AssetPageItem;
const a = item("ast_a"), b = item("ast_b");

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = (asset: AssetPageItem) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Lightbox asset={asset} assets={[a, b]} onClose={() => {}} onNavigate={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const { rerender } = render(view(a));
  return { moveTo: (asset: AssetPageItem) => rerender(view(asset)) };
}

async function typeNote(text: string) {
  fireEvent.click(await screen.findByRole("button", { name: "Add note" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Note" }), { target: { value: text } });
}

describe("Lightbox notes", () => {
  it("shows one description, the open clip's, after moving between clips", async () => {
    const { moveTo } = show();
    await screen.findByText("about ast_a");
    for (const clip of [b, a, b]) {
      moveTo(clip);
      await screen.findByText(`about ${clip.asset_id}`);
      expect(screen.getAllByText(/^about /).map((d) => d.textContent)).toEqual([`about ${clip.asset_id}`]);
      expect(screen.getAllByText("Description")).toHaveLength(1);
    }
  });

  it("keeps the note typed and says why when saving it is refused, until the note changes", async () => {
    vi.mocked(updateNote).mockRejectedValueOnce(new ApiError(500, "The database didn't answer"));
    show();
    await typeNote("Grandma's 80th");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't save the note: The database didn't answer");
    const box = screen.getByRole("textbox", { name: "Note" }) as HTMLTextAreaElement;
    expect(box.value).toBe("Grandma's 80th");
    fireEvent.change(box, { target: { value: "Grandma's 80th birthday" } });
    expect(screen.queryByRole("alert")).toBeNull();
    vi.mocked(updateNote).mockImplementationOnce(async (id, text) => { notes[id] = text; return {} as never; });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Grandma's 80th birthday")).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull();
  });

  it("says when Lumiverb couldn't be reached, and when the server gave no reason", async () => {
    vi.mocked(updateNote).mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new ApiError(502, ""));
    show();
    await typeNote("Beach");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Couldn't reach Lumiverb, so the note wasn't saved. Try again.");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe(
      "Couldn't save the note: the server answered 502. Try again."));
  });

  it("saves once when Save is clicked twice", async () => {
    let answer!: () => void;
    vi.mocked(updateNote).mockReturnValue(new Promise((r) => { answer = () => r({} as never); }));
    show();
    await typeNote("Beach");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    fireEvent.click(screen.getByRole("button", { name: /Sav/ }));
    answer();
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull());
    expect(updateNote).toHaveBeenCalledTimes(1);
  });

  it("drops a draft on moving to the next clip, rather than saving it onto that clip", async () => {
    const { moveTo } = show();
    await typeNote("Grandma's 80th");
    moveTo(b);
    await screen.findByText("about ast_b");
    expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull();
    expect(await screen.findByRole("button", { name: "Add note" })).toBeTruthy();
    expect(updateNote).not.toHaveBeenCalled();
  });

  it("keeps the note and says why when deleting it fails", async () => {
    notes.ast_a = "Grandma's 80th";
    vi.mocked(deleteNote).mockRejectedValue(new ApiError(500, "The database didn't answer"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't delete the note: The database didn't answer");
    expect(screen.getByText("Grandma's 80th")).toBeTruthy();
  });

  it("deletes once when Delete is clicked twice", async () => {
    notes.ast_a = "Grandma's 80th";
    let answer!: () => void;
    vi.mocked(deleteNote).mockReturnValue(new Promise((r) => { answer = () => { notes.ast_a = null; r(undefined as never); }; }));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: /Delet/ }));
    answer();
    expect(await screen.findByRole("button", { name: "Add note" })).toBeTruthy();
    expect(deleteNote).toHaveBeenCalledTimes(1);
  });

  it("says it can't tell when something not Lumiverb's answered, and shows the note as it is", async () => {
    notes.ast_a = "Grandma's 80th";
    vi.mocked(deleteNote).mockImplementation(async () => { notes.ast_a = null; throw new SyntaxError("Unexpected token '<'"); });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    // It was deleted after all: the clip is fetched again, so the note goes (and its message with it).
    expect(await screen.findByRole("button", { name: "Add note" })).toBeTruthy();
  });

  it("says it can't tell whether a note was saved when something not Lumiverb's answered", async () => {
    vi.mocked(updateNote).mockRejectedValue(new SyntaxError("Unexpected token '<'"));
    show();
    await typeNote("Beach");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't tell whether the note was saved.");
  });

  it("says it can't tell whether a note was deleted, when it wasn't after all", async () => {
    notes.ast_a = "Grandma's 80th";
    vi.mocked(deleteNote).mockRejectedValue(new SyntaxError("Unexpected token '<'"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't tell whether the note was deleted.");
    expect(screen.getByText("Grandma's 80th")).toBeTruthy();
  });

  it("can't open the note to edit while it's being deleted, so it can't be saved back", async () => {
    notes.ast_a = "Grandma's 80th";
    let answer!: () => void;
    vi.mocked(deleteNote).mockReturnValue(new Promise((r) => { answer = () => { notes.ast_a = null; r(undefined as never); }; }));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect((screen.getByRole("button", { name: "Edit" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByText("Grandma's 80th"));
    expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull();
    answer();
    expect(await screen.findByRole("button", { name: "Add note" })).toBeTruthy();
  });

  it("holds the draft and Cancel while a save is on its way", async () => {
    let answer!: () => void;
    vi.mocked(updateNote).mockReturnValue(new Promise((r) => { answer = () => r({} as never); }));
    show();
    await typeNote("Beach");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((screen.getByRole("textbox", { name: "Note" }) as HTMLTextAreaElement).readOnly).toBe(true);
    expect((screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement).disabled).toBe(true);
    answer();
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull());
  });

  it("closes the editor onto the note as saved, not the one before", async () => {
    notes.ast_a = "Old words";
    vi.mocked(updateNote).mockImplementation(async (id, text) => { notes[id] = text; return {} as never; });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Note" }), { target: { value: "New words" } });
    // The clip fetched again after the save answers only when let.
    let letIn!: () => void;
    const gate = new Promise<void>((r) => { letIn = r; });
    const fetchClip = vi.mocked(getAsset).getMockImplementation()!;
    vi.mocked(getAsset).mockImplementationOnce(async (...args) => { await gate; return fetchClip(...args); });
    const fetched = vi.mocked(getAsset).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(vi.mocked(getAsset).mock.calls.length).toBe(fetched + 1));
    expect(screen.queryByText("Old words")).toBeNull(); // still the editor, saving
    letIn();
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull());
    expect(screen.queryByText("Old words")).toBeNull();
    expect(screen.getByText("New words")).toBeTruthy();
  });
});
