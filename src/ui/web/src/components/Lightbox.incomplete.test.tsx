import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import { getAsset } from "../api/client";
import type { AssetPageItem } from "../api/types";

let cutOff = true;
vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role: "viewer" })),
  listLibraries: vi.fn(async () => [{ library_id: "lib_1", name: "Trips", role: "viewer" }]),
  getAsset: vi.fn(async (id: string) => ({
    asset_id: id, library_id: "lib_1", rel_path: `Paris/${id}.jpg`, media_type: "image", status: "active",
    proxy_key: null, thumbnail_key: null, width: 100, height: 100, file_size: null, content_hash: null,
    taken_at: null, duration_sec: null, note: null, note_author: null, note_updated_at: null,
    ai_description: null, ai_tags: [], video_facet: null, corrected: [], cut_off: cutOff,
  })),
  findSimilar: vi.fn(async () => ({ hits: [] })),
  listFaces: vi.fn(async () => ({ faces: [] })),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));

afterEach(cleanup);

const item = {
  asset_id: "ast_a", rel_path: "Paris/ast_a.jpg", file_size: 0, media_type: "image", width: 100, height: 100,
  status: "active", face_count: 0,
} as unknown as AssetPageItem;

function open() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}><MemoryRouter>
      <Lightbox asset={item} assets={[item]} onClose={() => {}} onNavigate={() => {}} />
    </MemoryRouter></QueryClientProvider>);
}

describe("A photo whose file is incomplete", () => {
  it("says so in one line, with help", async () => {
    cutOff = true;
    open();
    expect(await screen.findByText(/This file is incomplete: its end is missing\. It may still open\./)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Help: incomplete files" }).getAttribute("href"))
      .toContain("#incomplete-files");
  });

  it("says nothing of a whole one", async () => {
    cutOff = false;
    open();
    await waitFor(() => expect(getAsset).toHaveBeenCalled());
    await screen.findAllByText(/ast_a/);
    expect(screen.queryByText(/incomplete/)).toBeNull();
  });
});
