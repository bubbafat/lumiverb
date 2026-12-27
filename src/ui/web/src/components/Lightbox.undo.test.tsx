import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import { ApiError, deleteTranscript, getAsset, uploadTranscript } from "../api/client";
import type { AssetPageItem } from "../api/types";

const SRT = "1\n00:00:00,000 --> 00:00:02,000\nHappy birthday, Grandma\n";

// The video as the server has it.
const clip = { srt: SRT as string | null, source: "manual" as string | null, note: null as string | null };
let role = "editor";

vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role })),
  listLibraries: vi.fn(async () => [{ library_id: "lib_1", name: "Trips", role }]),
  getAsset: vi.fn(async () => ({
    asset_id: "ast_1", library_id: "", rel_path: "", media_type: "video", status: "active",
    proxy_key: null, thumbnail_key: null, width: 1280, height: 720, file_size: null, content_hash: null,
    taken_at: null, duration_sec: 25, transcript_srt: clip.srt, transcript_language: clip.srt ? "en" : null,
    transcript_source: clip.srt ? clip.source : null, note: clip.note, note_author: null,
    note_updated_at: clip.note ? "2026-01-02T03:04:05+00:00" : null, ai_tags: [], video_facet: null, corrected: [],
  })),
  findSimilar: vi.fn(async () => ({ hits: [] })),
  listFaces: vi.fn(async () => ({ faces: [] })),
  deleteTranscript: vi.fn(async () => { clip.srt = null; }),
  uploadTranscript: vi.fn(async (_id: string, srt: string) => {
    clip.srt = srt;
    clip.source = "manual";
    return { asset_id: "ast_1", status: "ok" };
  }),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));
vi.mock("../api/usePlayback", () => ({
  usePlayback: () => ({ src: "/v1/stream/t", source: "lumiverb.video.analysis_proxy", whole: true, maxSeconds: 10, isLoading: false, renew: () => {}, failed: false }),
}));

afterEach(() => {
  cleanup();
  Object.assign(clip, { srt: SRT, source: "manual", note: null });
  role = "editor";
  vi.clearAllMocks();
});

const asset = {
  asset_id: "ast_1", rel_path: "", file_size: 0, file_mtime: null, content_hash: null, media_type: "video",
  width: 1280, height: 720, taken_at: null, status: "active", duration_sec: 25, camera_make: null,
  camera_model: null, iso: null, aperture: null, focal_length: null, focal_length_35mm: null,
  lens_model: null, flash_fired: null, gps_lat: null, gps_lon: null, face_count: 0, created_at: null,
} as AssetPageItem;

function show(isPublic = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Lightbox asset={asset} assets={[asset]} onClose={() => {}} onNavigate={() => {}}
          isPublic={isPublic} publicProjectId={isPublic ? "prj_1" : undefined} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return {
    /** The page asks for the clip again, as it does every ten seconds, and has the answer. */
    askAgain: () => act(async () => {
      await client.invalidateQueries({ queryKey: ["asset", "ast_1"] });
      await new Promise((r) => setTimeout(r, 0));
    }),
  };
}

const srtFile = (line: string) =>
  new File([`1\n00:00:00,000 --> 00:00:01,000\n${line}\n`], "x.srt", { type: "text/plain" });

describe("Lightbox: a person's transcript, removed", () => {
  it("is removed at once, and Undo uploads it again as it was", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: /Remove your transcript/ }));
    expect((await screen.findByText("Removed.")).getAttribute("role")).toBe("status");
    expect(deleteTranscript).toHaveBeenCalledWith("ast_1", "manual");
    await screen.findByText("Upload SRT");
    expect(screen.queryByText("Happy birthday, Grandma")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("Happy birthday, Grandma")).toBeTruthy();
    expect(uploadTranscript).toHaveBeenCalledWith("ast_1", SRT, "en");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
  });

  it("says why when it couldn't be put back, and keeps the offer", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: /Remove your transcript/ }));
    vi.mocked(uploadTranscript).mockRejectedValueOnce(new ApiError(500, "The database didn't answer"));
    fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't put it back: The database didn't answer");
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
  });

  it("isn't put back over another one uploaded since", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: /Remove your transcript/ }));
    await screen.findByRole("button", { name: "Undo" });
    fireEvent.change(await screen.findByLabelText("Upload SRT"), { target: { files: [srtFile("Many happy returns")] } });
    expect(await screen.findByText("Many happy returns")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
  });

  it("can still be put back once the machine has made its own, but not over one a person put there instead", async () => {
    const { askAgain } = show();
    fireEvent.click(await screen.findByRole("button", { name: /Remove your transcript/ }));
    await screen.findByRole("button", { name: "Undo" });
    await screen.findByText("Upload SRT");
    // The machine makes one again.
    clip.srt = "1\n00:00:00,000 --> 00:00:02,000\nhappy birthday grandma\n";
    clip.source = "lumiverb.video.transcript";
    await askAgain();
    expect(await screen.findByText("happy birthday grandma")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
    // Someone replaces that with their own.
    fireEvent.change(screen.getByLabelText("Replace"), { target: { files: [srtFile("Many happy returns")] } });
    expect(await screen.findByText("Many happy returns")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
  });

  it("offers no Undo for the machine's: that one is removed for good", async () => {
    clip.source = "lumiverb.video.transcript";
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Remove the machine's transcript for good" }));
    await screen.findByText("Upload SRT");
    expect(deleteTranscript).toHaveBeenCalledWith("ast_1", "machine");
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    expect(screen.queryByText("Removed.")).toBeNull();
  });
});

describe("Lightbox: someone who can't edit sees what they saw before", () => {
  it("a viewer has no Delete on a note and no Remove on a transcript, so no Undo", async () => {
    role = "viewer";
    clip.note = "Grandma's 80th";
    show();
    expect(await screen.findByText("Grandma's 80th")).toBeTruthy();
    await screen.findByText("Happy birthday, Grandma");
    for (const name of ["Delete", "Edit", "Undo", "Add note", "Try again"]) {
      expect(screen.queryByRole("button", { name }), name).toBeNull();
    }
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    // A click on the note opens nothing.
    fireEvent.click(screen.getByText("Grandma's 80th"));
    expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull();
  });

  it("a viewer whose clip's details didn't load is shown what they were before", async () => {
    role = "viewer";
    vi.mocked(getAsset).mockRejectedValueOnce(new ApiError(404, "Asset not found"));
    show();
    expect(await screen.findByText("No description yet")).toBeTruthy();
    await waitFor(() => expect(getAsset).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("and so is a visitor to a public page", async () => {
    vi.mocked(getAsset).mockRejectedValueOnce(new ApiError(404, "Asset not found"));
    show(true);
    expect(await screen.findByText("No description yet")).toBeTruthy();
    await waitFor(() => expect(getAsset).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText("Notes")).toBeNull();
  });

  it("a visitor sees a transcript and a note with nothing to remove", async () => {
    clip.note = "Grandma's 80th";
    show(true);
    expect(await screen.findByText("Grandma's 80th")).toBeTruthy();
    await screen.findByText("Happy birthday, Grandma");
    for (const name of ["Delete", "Edit", "Undo", "Add note"]) {
      expect(screen.queryByRole("button", { name }), name).toBeNull();
    }
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
  });
});
