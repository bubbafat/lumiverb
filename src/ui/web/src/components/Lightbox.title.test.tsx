import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import type { AssetPageItem } from "../api/types";
import { photoTitle } from "../lib/pageTitle";

vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role: "viewer" })),
  listLibraries: vi.fn(async () => [{ library_id: "lib_1", name: "Trips", role: "viewer" }]),
  getAsset: vi.fn(async (id: string) => ({
    asset_id: id, library_id: "lib_1", rel_path: `Paris/${id}.jpg`, media_type: "image", status: "active",
    proxy_key: null, thumbnail_key: null, width: 100, height: 100, file_size: null, content_hash: null,
    taken_at: "2024-06-12T09:00:00Z", duration_sec: null, note: null, note_author: null, note_updated_at: null,
    ai_description: null, ai_tags: [], video_facet: null, corrected: [],
  })),
  findSimilar: vi.fn(async () => ({ hits: [] })),
  listFaces: vi.fn(async () => ({ faces: [] })),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));

afterEach(cleanup);

const item = {
  asset_id: "ast_a", rel_path: "Paris/ast_a.jpg", file_size: 0, file_mtime: null, content_hash: null,
  media_type: "image", width: 100, height: 100, taken_at: "2024-06-12T09:00:00Z", status: "active",
  duration_sec: null, camera_make: null, camera_model: null, iso: null, aperture: null, focal_length: null,
  focal_length_35mm: null, lens_model: null, flash_fired: null, gps_lat: 48.8, gps_lon: 2.3, face_count: 0,
  created_at: null,
} as AssetPageItem;

describe("Lightbox's title", () => {
  it("puts the open photo's date first, never its file name, and goes when it closes", async () => {
    document.title = "Lumiverb";
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <Lightbox asset={item} assets={[item]} onClose={() => {}} onNavigate={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(document.title).toBe(`${photoTitle(item.taken_at, item.media_type)} · Lumiverb`));
    expect(document.title).not.toMatch(/ast_a|Paris/);
    unmount();
    expect(document.title).toBe("Lumiverb");
  });
});
