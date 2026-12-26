import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import type { AssetPageItem } from "../api/types";

const me = vi.hoisted(() => ({ now: { role: "viewer", demo: false } }));
vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => me.now),
  listLibraries: vi.fn(async () => []),
  listLinks: vi.fn(async () => ({ items: [] })),
  getAsset: vi.fn(async (id: string) => ({
    asset_id: id, library_id: "lib_1", rel_path: `${id}.jpg`, media_type: "image", status: "active", width: 1, height: 1,
    ai_tags: [], corrected: [],
  })),
  findSimilar: vi.fn(async () => ({ hits: [] })),
  listFaces: vi.fn(async () => ({ faces: [] })),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));

afterEach(cleanup);

const item = { asset_id: "ast_a", rel_path: "ast_a.jpg", file_size: 0, media_type: "image", width: 1, height: 1,
  status: "active", face_count: 0 } as AssetPageItem;

function open(isPublic = false) {
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <Lightbox asset={item} assets={[item]} onClose={onClose} onNavigate={() => {}} isPublic={isPublic} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return onClose;
}

describe("Link to this photo, in the viewer", () => {
  it("is a viewer's too, and Escape closes the box, not the photo", async () => {
    me.now = { role: "viewer", demo: false };
    const onClose = open();
    fireEvent.click(await screen.findByRole("button", { name: "Link to this photo" }));
    expect(screen.getByRole("dialog", { name: "Link to this photo" })).toBeTruthy();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Link to this photo" })).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });

  it.each([["someone trying a demo", true, false], ["a visitor", false, true]])("isn't offered to %s", async (_, demo, isPublic) => {
    me.now = { role: "viewer", demo };
    open(isPublic);
    await new Promise((done) => setTimeout(done, 50));
    expect(screen.queryByRole("button", { name: /^Link to this/ })).toBeNull();
  });
});
