import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import type { AssetPageItem } from "../api/types";

// The clips' notes, as the server has them, and when each was written.
const notes: Record<string, string | null> = {};
const times: Record<string, string | null> = {};
const T1 = "2026-01-02T03:04:05+00:00", T2 = "2026-01-02T03:05:00+00:00", T3 = "2026-01-02T03:06:00+00:00";

vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role: "editor" })),
  listLibraries: vi.fn(async () => [{ library_id: "lib_1", name: "Trips", role: "editor" }]),
  getAsset: vi.fn(async (id: string) => ({
    asset_id: id, library_id: "", rel_path: `${id}.jpg`, media_type: "image", status: "active",
    proxy_key: null, thumbnail_key: null, width: 100, height: 100, file_size: null, content_hash: null,
    taken_at: null, duration_sec: null, note: notes[id] ?? null, note_author: null, note_updated_at: times[id] ?? null,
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
  for (const id of Object.keys(times)) delete times[id];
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
  return {
    moveTo: (asset: AssetPageItem) => rerender(view(asset)),
    /** The page asks for the clip again, as it does every ten seconds, and has the answer. */
    askAgain: () => act(async () => {
      await client.invalidateQueries({ queryKey: ["asset", "ast_a"] });
      await new Promise((r) => setTimeout(r, 0));  // the page is told a moment after the answer arrives
    }),
  };
}

/** The server with a note on ast_a, saving and deleting as asked. */
function serverWith(note: string) {
  notes.ast_a = note;
  times.ast_a = T1;
  vi.mocked(updateNote).mockImplementation(async (id, text) => {
    notes[id] = text;
    times[id] = T3;
    return { note: text, note_author: null, note_updated_at: T3 };
  });
  vi.mocked(deleteNote).mockImplementation(async (id) => {
    notes[id] = null;
    times[id] = null;
    return { note: null, note_author: null, note_updated_at: null };
  });
}

const noteBox = () => screen.getByRole("textbox", { name: "Note" }) as HTMLTextAreaElement;
const noteChanged = (note: string | null, at: string | null) =>
  new ApiError(409, "The clip's note changed since this one was started. Nothing was saved.", "note_changed",
    { note, note_author: null, note_updated_at: at });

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

describe("Lightbox notes: a clip whose details didn't load", () => {
  it("says so in place of its description, tags and note, with nothing to edit; Try again loads them", async () => {
    notes.ast_a = "Grandma's 80th";
    // The first ask and its one retry.
    vi.mocked(getAsset).mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));
    show();
    const alert = await screen.findByRole("alert", {}, { timeout: 4000 });
    expect(alert.textContent).toBe("Couldn't reach Lumiverb. Try again");
    // Not "none yet", which only an answer can say, and no way to write over what wasn't seen.
    expect(screen.queryByRole("button", { name: "Add note" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit description" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit tags" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit text in image" })).toBeNull();
    for (const none of ["No description yet", "No text found", "No tags yet", "Notes"]) {
      expect(screen.queryByText(none), none).toBeNull();
    }

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Grandma's 80th")).toBeTruthy();
    expect(screen.getByText("about ast_a")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Edit description" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("gives the server's reason", async () => {
    vi.mocked(getAsset).mockRejectedValueOnce(new ApiError(404, "Asset not found"));
    show();
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't load its details: Asset not found Try again");
    expect(screen.queryByRole("button", { name: "Add note" })).toBeNull();
  });

  it("keeps showing details it has when a later ask fails", async () => {
    notes.ast_a = "Grandma's 80th";
    const { askAgain } = show();
    await screen.findByText("Grandma's 80th");
    vi.mocked(getAsset).mockRejectedValueOnce(new ApiError(404, "Asset not found"));
    await askAgain();
    expect(screen.getByText("Grandma's 80th")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Edit" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });
});

describe("Lightbox notes: a note that changes while it's being edited", () => {
  it("says which note a save is written over", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(noteBox(), { target: { value: "Grandma's 80th birthday" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(updateNote).toHaveBeenCalledWith("ast_a", "Grandma's 80th birthday", T1));
  });

  it("says a new note is written over none", async () => {
    vi.mocked(updateNote).mockResolvedValue({ note: "Beach", note_author: null, note_updated_at: T1 });
    show();
    await typeNote("Beach");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(updateNote).toHaveBeenCalledWith("ast_a", "Beach", null));
  });

  it("shows the note as it is now beside the draft, and Save is then over that one", async () => {
    serverWith("Grandma's 80th");
    const { askAgain } = show();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(noteBox(), { target: { value: "Grandma's 80th birthday" } });
    expect(screen.queryByText(/while you were writing/)).toBeNull();

    // Someone else saves another.
    notes.ast_a = "Beach day";
    times.ast_a = T2;
    await askAgain();
    expect(await screen.findByText("This note changed while you were writing. It now says:")).toBeTruthy();
    expect(screen.getByText("Beach day")).toBeTruthy();
    expect(screen.getByText("Save replaces it.")).toBeTruthy();
    expect(noteBox().value).toBe("Grandma's 80th birthday");

    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(updateNote).toHaveBeenCalledWith("ast_a", "Grandma's 80th birthday", T2));
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull());
    expect(screen.queryByText(/while you were writing/)).toBeNull();
  });

  it("says when the note was deleted meanwhile", async () => {
    serverWith("Grandma's 80th");
    const { askAgain } = show();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(noteBox(), { target: { value: "Grandma's 80th birthday" } });
    notes.ast_a = null;
    times.ast_a = null;
    await askAgain();
    expect(await screen.findByText("This note was deleted while you were writing. Save adds yours.")).toBeTruthy();
    expect(noteBox().value).toBe("Grandma's 80th birthday");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(updateNote).toHaveBeenCalledWith("ast_a", "Grandma's 80th birthday", null));
  });

  it("says when a note was added while a new one was being written", async () => {
    const { askAgain } = show();
    await typeNote("Beach");
    notes.ast_a = "Grandma's 80th";
    times.ast_a = T2;
    await askAgain();
    expect(await screen.findByText("A note was added while you were writing. It says:")).toBeTruthy();
    expect(screen.getByText("Grandma's 80th")).toBeTruthy();
    expect(noteBox().value).toBe("Beach");
  });

  it("keeps the draft and shows the note there is when the server says it changed", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(noteBox(), { target: { value: "Grandma's 80th birthday" } });
    // Another was saved since the page last asked: the server refuses, with the note it has.
    notes.ast_a = "Beach day";
    times.ast_a = T2;
    vi.mocked(updateNote).mockRejectedValueOnce(noteChanged("Beach day", T2));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Not saved: the note changed while you were writing.")).toBeTruthy();
    expect(await screen.findByText("Beach day")).toBeTruthy();
    expect(screen.getByText("This note changed while you were writing. It now says:")).toBeTruthy();
    expect(noteBox().value).toBe("Grandma's 80th birthday");

    // Seen, a second Save is over that one.
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(updateNote).toHaveBeenLastCalledWith("ast_a", "Grandma's 80th birthday", T2));
    expect(await screen.findByText("Grandma's 80th birthday")).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull();
  });
});

describe("Lightbox notes: a save the page couldn't ask about afterwards", () => {
  it("shows the other note from the server's refusal itself, and Save is then over that one", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(noteBox(), { target: { value: "Grandma's 80th birthday" } });
    notes.ast_a = "Beach day";
    times.ast_a = T2;
    // The save is refused, with the note there is; asking for the clip again afterwards isn't answered.
    vi.mocked(updateNote).mockImplementationOnce(async () => {
      vi.mocked(getAsset).mockRejectedValueOnce(new ApiError(404, "Asset not found"));
      throw noteChanged("Beach day", T2);
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Beach day")).toBeTruthy();
    expect(noteBox().value).toBe("Grandma's 80th birthday");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(updateNote).toHaveBeenLastCalledWith("ast_a", "Grandma's 80th birthday", T2));
  });

  it("closes onto the note as saved, and the next edit is over that one", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(noteBox(), { target: { value: "Grandma's 80th birthday" } });
    // The save is answered; asking for the clip again afterwards isn't.
    vi.mocked(updateNote).mockImplementationOnce(async (id, text) => {
      notes[id] = text;
      times[id] = T3;
      vi.mocked(getAsset).mockRejectedValueOnce(new ApiError(404, "Asset not found"));
      return { note: text, note_author: null, note_updated_at: T3 };
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Grandma's 80th birthday")).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(noteBox().value).toBe("Grandma's 80th birthday");
    fireEvent.change(noteBox(), { target: { value: "Grandma's 80th birthday party" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(updateNote).toHaveBeenLastCalledWith("ast_a", "Grandma's 80th birthday party", T3));
    expect(screen.queryByText(/while you were writing/)).toBeNull();
  });
});

describe("Lightbox notes: Delete, then Undo", () => {
  it("deletes at once, says so, and Undo saves the note again", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect((await screen.findByText("Deleted.")).getAttribute("role")).toBe("status");
    expect(deleteNote).toHaveBeenCalledWith("ast_a", T1);  // the note on the page, and no other
    expect(screen.queryByText("Grandma's 80th")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("Grandma's 80th")).toBeTruthy();
    // Over none: a note someone wrote since isn't replaced.
    expect(updateNote).toHaveBeenCalledWith("ast_a", "Grandma's 80th", null);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
  });

  it("moves the keyboard to Undo when Delete was pressed with it", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));  // Enter or Space: no mouse press in it
    const undo = await screen.findByRole("button", { name: "Undo" });
    expect(document.activeElement).toBe(undo);
  });

  it("leaves the focus alone after a mouse click on Delete", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }), { detail: 1 });
    const undo = await screen.findByRole("button", { name: "Undo" });
    expect(document.activeElement).not.toBe(undo);
  });

  it("doesn't delete a note saved since the page last asked: it shows that one, with no Undo", async () => {
    serverWith("Grandma's 80th");
    show();
    const del = await screen.findByRole("button", { name: "Delete" });
    // Someone else saves another; the page hasn't asked again yet.
    notes.ast_a = "Grandma's 80th, with Rex";
    times.ast_a = T2;
    vi.mocked(deleteNote).mockRejectedValueOnce(noteChanged("Grandma's 80th, with Rex", T2));
    fireEvent.click(del);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Not deleted: the note changed since you saw it.");
    expect(screen.getByText("Grandma's 80th, with Rex")).toBeTruthy();
    expect(deleteNote).toHaveBeenCalledWith("ast_a", T1);
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("offers no Undo when deleting failed", async () => {
    serverWith("Grandma's 80th");
    vi.mocked(deleteNote).mockRejectedValue(new ApiError(500, "The database didn't answer"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await screen.findByRole("alert");
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("doesn't put it back over a note written since, and says so", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await screen.findByText("Deleted.");
    notes.ast_a = "Beach day";
    times.ast_a = T2;
    vi.mocked(updateNote).mockRejectedValueOnce(noteChanged("Beach day", T2));
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Not put back: another note has been written since.");
    expect(screen.getByText("Beach day")).toBeTruthy();
    expect(updateNote).toHaveBeenLastCalledWith("ast_a", "Grandma's 80th", null);
    // Nothing left to undo: the offer could only fail again.
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
  });

  it("drops the offer when the page learns another note has been written", async () => {
    serverWith("Grandma's 80th");
    const { askAgain } = show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await screen.findByRole("button", { name: "Undo" });
    notes.ast_a = "Beach day";
    times.ast_a = T2;
    await askAgain();
    expect(await screen.findByText("Beach day")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
    expect(updateNote).not.toHaveBeenCalled();
  });

  it("says nothing when someone else deleted it in the meantime: it's gone, as asked", async () => {
    serverWith("Grandma's 80th");
    const { askAgain } = show();
    const del = await screen.findByRole("button", { name: "Delete" });
    notes.ast_a = null;
    times.ast_a = null;
    vi.mocked(deleteNote).mockRejectedValueOnce(noteChanged(null, null));
    fireEvent.click(del);
    expect(await screen.findByRole("button", { name: "Add note" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    // Nor later, beside a note written afterwards.
    notes.ast_a = "Beach day";
    times.ast_a = T2;
    await askAgain();
    expect(await screen.findByText("Beach day")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("drops the offer when a new note is started instead", async () => {
    serverWith("Grandma's 80th");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await screen.findByText("Deleted.");
    fireEvent.click(await screen.findByRole("button", { name: "Add note" }));
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("drops the offer on moving to another clip", async () => {
    serverWith("Grandma's 80th");
    const { moveTo } = show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await screen.findByText("Deleted.");
    moveTo(b);
    await screen.findByText("about ast_b");
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });
});

