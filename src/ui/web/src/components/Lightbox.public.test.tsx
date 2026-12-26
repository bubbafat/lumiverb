import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import { getAsset } from "../api/client";
import type { AssetPageItem } from "../api/types";

const detail = {
  asset_id: "ast_1", library_id: "", rel_path: "", media_type: "video", status: "active",
  proxy_key: null, thumbnail_key: null, width: 1280, height: 720, file_size: null, content_hash: null,
  taken_at: null, duration_sec: 25, transcript_srt: null, transcript_language: null,
  note: null, note_author: null, note_updated_at: null, ai_tags: [], video_facet: null,
};

let role = "editor";
// The libraries the person sees, with their role on each: by default one, where it's the account's.
let libraries: { library_id: string; name: string; role: string }[] | null = null;

vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role })),
  // A clip goes by its library's role: by default the same as the account's.
  listLibraries: vi.fn(async () => libraries ?? [{ library_id: "lib_1", name: "Trips", role }]),
  getAsset: vi.fn(async () => detail),
  findSimilar: vi.fn(async () => ({ hits: [] })),
  listFaces: vi.fn(async () => ({ faces: [] })),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));
vi.mock("../api/usePlayback", () => ({
  usePlayback: () => ({ src: "/v1/stream/t", source: "lumiverb.video.analysis_proxy", whole: true, maxSeconds: 10, isLoading: false, renew: () => {}, failed: false }),
}));

afterEach(() => {
  cleanup();
  role = "editor";
  libraries = null;
  detail.library_id = "";
  vi.clearAllMocks();
});

const asset = {
  asset_id: "ast_1", rel_path: "", file_size: 0, file_mtime: null, content_hash: null, media_type: "video",
  width: 1280, height: 720, taken_at: null, status: "active", duration_sec: 25, camera_make: null,
  camera_model: null, iso: null, aperture: null, focal_length: null, focal_length_35mm: null,
  lens_model: null, flash_fired: null, gps_lat: null, gps_lon: null, face_count: 0, created_at: null,
} as AssetPageItem;

const onArchive = vi.fn();
const onTrash = vi.fn();

function renderLightbox(isPublic: boolean, client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Lightbox
          asset={asset}
          assets={[asset]}
          onClose={() => {}}
          onNavigate={() => {}}
          onRatingChange={() => {}}
          onAddToProject={() => {}}
          onArchive={onArchive}
          onTrash={onTrash}
          isPublic={isPublic}
          publicProjectId={isPublic ? "prj_1" : undefined}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Lightbox on a public page", () => {
  it("offers a visitor nothing they can't do", async () => {
    renderLightbox(true);
    await screen.findByText(/Dimensions/);
    for (const text of ["Add note", "Upload SRT", "Add to project", "Rating", "Favorite", "Stars", "Colors", "Faces",
                        "Archive", "Move to trash"]) {
      expect(screen.queryByText(text), text).toBeNull();
    }
    // Withheld isn't zero, and an empty section isn't shown.
    expect(screen.queryByText("0 B")).toBeNull();
    expect(screen.queryByText("Notes")).toBeNull();
  });

  it("offers Report where the server takes them, and never to someone signed in", async () => {
    renderLightbox(true);
    await screen.findByText(/Dimensions/);
    expect(screen.queryByRole("button", { name: /^Report/ })).toBeNull();
    cleanup();
    vi.mocked(getAsset).mockResolvedValue({ ...detail, can_report: true } as never);
    try {
      renderLightbox(true);
      fireEvent.click(await screen.findByRole("button", { name: "Report this video" }));
      expect(screen.getByRole("dialog", { name: "Report this video" })).toBeTruthy();
      cleanup();
      renderLightbox(false);
      await screen.findByText(/Dimensions/);
      expect(screen.queryByRole("button", { name: /^Report/ })).toBeNull();
    } finally {
      vi.mocked(getAsset).mockResolvedValue(detail as never);
    }
  });

  it("offers a visitor no faces on a photo that has some", async () => {
    const photo = { ...asset, asset_id: "ast_2", media_type: "image", face_count: 3 } as AssetPageItem;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <Lightbox asset={photo} assets={[photo]} onClose={() => {}} onNavigate={() => {}} isPublic publicLibraryId="lib_1" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByText(/Dimensions/);
    expect(screen.queryByText(/Show faces/)).toBeNull();
    expect(screen.queryByText("Faces")).toBeNull();
  });

  it("says when a clip was taken by the camera's clock, wherever the viewer is", async () => {
    vi.stubEnv("TZ", "Asia/Tokyo");
    try {
      expect(new Date(2025, 10, 14).getTimezoneOffset()).toBe(-540);
      const said = new Date(2025, 10, 14, 15, 43, 31).toLocaleString(); // as this machine's language writes it
      const show = (dated: AssetPageItem, more: object) => render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <MemoryRouter>
            <Lightbox asset={dated} assets={[dated]} onClose={() => {}} onNavigate={() => {}} {...more} />
          </MemoryRouter>
        </QueryClientProvider>,
      );
      // Only a file's date, and nothing to click.
      show({ ...asset, file_mtime: "2025-11-14T15:43:31+00:00" }, { isPublic: true, publicLibraryId: "lib_1" });
      expect((await screen.findByText(said)).tagName).toBe("SPAN");
      cleanup();
      // A taken date, which filters by the day it says.
      vi.mocked(getAsset).mockResolvedValueOnce({ ...detail, taken_at: "2025-11-14T15:43:31+00:00" } as never);
      const onDateClick = vi.fn();
      show(asset, { onDateClick });
      fireEvent.click(await screen.findByRole("button", { name: said }));
      expect(onDateClick).toHaveBeenCalledWith("2025-11-14");
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("signed in, the editing controls are there", async () => {
    renderLightbox(false);
    await screen.findByText(/Dimensions/);
    screen.getByText("Add note");
    await screen.findByText("Upload SRT");
    screen.getByText("Add to project");
  });

  it("a viewer can't upload a transcript", async () => {
    role = "viewer";
    renderLightbox(false);
    await screen.findByText(/Dimensions/);
    await screen.findByText("No transcript");
    expect(screen.queryByText("Upload SRT")).toBeNull();
  });
});

describe("Lightbox signed in", () => {
  it("shows a video's still before it plays", async () => {
    const { container } = renderLightbox(false);
    await screen.findByText(/Dimensions/);
    const video = container.querySelector("video") as HTMLVideoElement;
    expect(video.getAttribute("poster")).toBe("blob:x");
    expect(video.getAttribute("src")).toBe("/v1/stream/t");
  });

  it("archives or trashes the clip it shows", async () => {
    renderLightbox(false);
    fireEvent.click(await screen.findByRole("button", { name: "Archive" }));
    expect(onArchive).toHaveBeenCalledWith("ast_1");
    fireEvent.click(screen.getByRole("button", { name: "Move to trash" }));
    expect(onTrash).toHaveBeenCalledWith("ast_1");
  });

  it("goes by the clip's own library: an account editor who only views it can't archive, trash or correct it", async () => {
    detail.library_id = "lib_v";
    libraries = [
      { library_id: "lib_1", name: "Trips", role: "editor" },
      { library_id: "lib_v", name: "Family", role: "viewer" },
    ];
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderLightbox(false, client);
    await screen.findByText("No transcript");
    // Once the person and their libraries are known, what's shown is the answer, not the wait for it.
    await waitFor(() => {
      expect(client.getQueryData(["libraries", false])).toBeDefined();
      expect(client.getQueryData(["settings", "me"])).toBeDefined();
    });
    await act(async () => {});
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Move to trash" })).toBeNull();
    expect(screen.queryByText("Upload SRT")).toBeNull();
    screen.getByText("Add to project");  // projects go by the account's role
  });

  it("and an account viewer who edits the clip's library can", async () => {
    role = "viewer";
    detail.library_id = "lib_1";
    libraries = [{ library_id: "lib_1", name: "Trips", role: "editor" }];
    renderLightbox(false);
    await screen.findByRole("button", { name: "Archive" });
    await screen.findByText("Upload SRT");
  });

  it("fills the window where the browser has no element fullscreen (an iPhone)", async () => {
    // jsdom, like an iPhone, has no Element.requestFullscreen.
    expect(typeof HTMLElement.prototype.requestFullscreen).not.toBe("function");
    const { container } = renderLightbox(false);
    await screen.findByText(/Dimensions/);
    fireEvent.click(screen.getByRole("button", { name: "Enter fullscreen" }));
    expect(screen.getByRole("button", { name: "Exit fullscreen" })).toBeTruthy();
    expect(screen.queryByText(/Dimensions/)).toBeNull();  // the details are hidden
    expect(container.querySelector("video")!.className).not.toContain("55svh");
  });
});
