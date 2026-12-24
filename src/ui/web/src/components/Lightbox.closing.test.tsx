/**
 * Tagging the face the viewer was opened on moves to the next photo, or closes, a moment later: not once the viewer
 * has already been closed (a swipe back), which would then go Back twice.
 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import type { AssetPageItem } from "../api/types";

const ada = { person_id: "per_ada", display_name: "Ada", face_count: 3 };
vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role: "editor" })),
  listLibraries: vi.fn(async () => [{ library_id: "lib_1", name: "Trips", role: "editor" }]),
  getAsset: vi.fn(async (id: string) => ({
    asset_id: id, library_id: "lib_1", rel_path: "party.jpg", media_type: "image", status: "active", taken_at: null,
    ai_tags: [], corrected: [], face_count: 1,
  })),
  listFaces: vi.fn(async () => ({ faces: [{ face_id: "f_new", bounding_box: { x: 0.1, y: 0.1, w: 0.2, h: 0.2 },
    detection_confidence: 0.9, person: null }] })),
  listPeople: vi.fn(async () => ({ items: [ada], next_cursor: null })),
  getNearestPeopleForFace: vi.fn(async () => [ada]),
  assignFace: vi.fn(async () => ({})),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));
vi.mock("./PluginFactsSection", () => ({ PluginFactsSection: () => null }));

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const photo = { asset_id: "ast_party", rel_path: "party.jpg", media_type: "image", face_count: 1, taken_at: null,
                file_size: 0, file_mtime: null, status: "active" } as AssetPageItem;

async function tagTheFace() {
  const onClose = vi.fn();
  const { unmount } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <Lightbox asset={photo} assets={[photo]} onClose={onClose} onNavigate={() => {}} highlightFaceId="f_new" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  for (let i = 0; i < 4; i++) await wait(20);
  fireEvent.click(screen.getByRole("button", { name: /^Ada/ }));
  await wait(20);
  expect(onClose).not.toHaveBeenCalled();
  return { onClose, unmount };
}

it("closes a moment after the last face is tagged", async () => {
  const { onClose } = await tagTheFace();
  await wait(400);
  expect(onClose).toHaveBeenCalledTimes(1);
});

it("does nothing more once the viewer was closed first", async () => {
  const { onClose, unmount } = await tagTheFace();
  unmount();
  await wait(400);
  expect(onClose).not.toHaveBeenCalled();
});
