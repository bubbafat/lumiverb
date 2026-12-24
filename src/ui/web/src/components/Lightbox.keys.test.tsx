/** Whose key it is: the viewer's, the browser's, a control's in it, or a box's open over it. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, createEvent, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import { ProjectPicker } from "./ProjectPicker";
import type { AssetPageItem } from "../api/types";

vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role: "editor" })),
  listLibraries: vi.fn(async () => [{ library_id: "lib_1", name: "Trips", role: "editor" }]),
  getAsset: vi.fn(async (id: string) => ({
    asset_id: id, library_id: "lib_1", rel_path: "a.jpg", media_type: "image", status: "active", taken_at: null,
    ai_tags: [], corrected: [], face_count: 1,
  })),
  listFaces: vi.fn(async () => ({ faces: [{ face_id: "f_1", bounding_box: { x: 0.1, y: 0.1, w: 0.2, h: 0.2 },
    detection_confidence: 0.9, person: null }] })),
  listPeople: vi.fn(async () => ({ items: [], next_cursor: null })),
  listProjects: vi.fn(async () => []),
  getNearestPeopleForFace: vi.fn(async () => []),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));
vi.mock("../api/usePlayback", () => ({
  usePlayback: () => ({ src: "/v1/stream/v", source: "x", whole: true, maxSeconds: null, isLoading: false,
                        renew: () => {}, failed: false }),
}));
vi.mock("./PluginFactsSection", () => ({ PluginFactsSection: () => null }));

beforeEach(() => { localStorage.clear(); });
afterEach(cleanup);

const clip = (n: number, media_type = "image") => ({ asset_id: `ast_${n}`, rel_path: `${n}.jpg`, media_type, face_count: 1,
  taken_at: null, file_size: 0, file_mtime: null, status: "active", duration_sec: media_type === "video" ? 9 : null }) as AssetPageItem;

const spies = { onClose: vi.fn(), onNavigate: vi.fn(), onRatingChange: vi.fn(), closePicker: vi.fn() };
function open({ kind = "image", picker = false } = {}) {
  Object.values(spies).forEach((s) => s.mockClear());
  const page = (viewer: boolean, picker: boolean) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <button type="button">tile</button>
        {viewer && <Lightbox asset={clip(1, kind)} assets={[clip(1, kind), clip(2)]} onClose={spies.onClose} onNavigate={spies.onNavigate}
          onRatingChange={spies.onRatingChange} rating={{ favorite: false, stars: 0, color: null }} />}
        {viewer && picker && <ProjectPicker assetIds={["ast_1"]} onClose={spies.closePicker} />}
      </MemoryRouter>
    </QueryClientProvider>
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { rerender } = render(page(false, false));
  screen.getByText("tile").focus();
  rerender(page(true, false));
  const pick = (open: boolean) => {
    if (open) screen.getByRole("button", { name: "Next" }).focus();
    rerender(page(true, open));
  };
  if (picker) pick(true);
  return { close: () => rerender(page(false, false)), pick };
}
/** Pressed where the focus is; whether the browser may still do its own thing with it. */
function press(key: string, held: { metaKey?: boolean; ctrlKey?: boolean; altKey?: boolean } = {}) {
  const at = document.activeElement ?? document.body;
  const event = createEvent.keyDown(at, { key, ...held });
  act(() => { fireEvent(at, event); });
  return !event.defaultPrevented;
}
const slideshow = () => screen.queryByText(/Slideshow on/) !== null;

describe("keys in the viewer", () => {
  it.each([{ metaKey: true }, { ctrlKey: true }, { altKey: true }])("leaves the browser's shortcuts alone (%o)", (held) => {
    open();
    for (const key of ["f", "3", "7", "0", "d", " ", "ArrowLeft", "ArrowRight"]) expect(press(key, held)).toBe(true);
    expect(spies.onRatingChange).not.toHaveBeenCalled();
    expect(spies.onNavigate).not.toHaveBeenCalled();
    expect(slideshow()).toBe(false);
    press("f");
    expect(spies.onRatingChange).toHaveBeenCalledWith("ast_1", { favorite: true });
  });

  it("takes the focus from the tile behind it, and gives it back", () => {
    const { close } = open();
    expect(document.activeElement).toBe(document.querySelector("[data-lightbox]"));
    close();
    expect(document.activeElement).toBe(screen.getByText("tile"));
  });

  it("starts the slideshow with Space, also after a click on a button", () => {
    open();
    const next = screen.getByRole("button", { name: "Next" });
    // jsdom calls every focus visible; after a mouse's click it isn't.
    vi.spyOn(next, "matches").mockImplementation((css) => css.split(",").some((one) => one.trim() === "button"));
    next.focus();
    expect(press(" ")).toBe(false);
    expect(slideshow()).toBe(true);
  });

  it("leaves Space to a button reached with Tab", () => {
    open();
    screen.getByRole("button", { name: "Close" }).focus();
    expect(press(" ")).toBe(true);
    expect(slideshow()).toBe(false);
  });

  it("leaves Space to a video that has the focus", () => {
    open({ kind: "video" });
    const video = document.querySelector("video")!;
    video.tabIndex = 0;  // jsdom's isn't focusable; a browser's with controls is
    video.focus();
    expect(document.activeElement).toBe(video);
    expect(press(" ")).toBe(true);
    expect(slideshow()).toBe(false);
    video.blur();
    press(" ");
    video.focus();
    press(" ");  // "press Space to stop", it says
    expect(slideshow()).toBe(false);
  });

  it("closes only the project picker with Esc while it's open", () => {
    const { pick } = open({ picker: true });
    press("Escape");  // its search box has the focus
    expect(spies.closePicker).toHaveBeenCalledTimes(1);
    (document.activeElement as HTMLElement).blur();
    press("f");
    press("Escape");
    expect(spies.closePicker).toHaveBeenCalledTimes(2);
    expect(spies.onRatingChange).not.toHaveBeenCalled();
    expect(spies.onClose).not.toHaveBeenCalled();
    pick(false);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Next" }));
  });

  it("leaves Esc to a word being composed", () => {
    open({ picker: true });
    act(() => { fireEvent.keyDown(document.activeElement!, { key: "Escape", isComposing: true }); });
    expect(spies.closePicker).not.toHaveBeenCalled();
  });

  it("closes a face's box first with Esc, also from its search box, then the viewer", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Show faces" }));
    await waitFor(() => expect(document.querySelector("div.border-2.border-white")).toBeTruthy());
    fireEvent.click(document.querySelector("div.border-2.border-white")!);
    const box = await screen.findByPlaceholderText("Search by name...");
    box.focus();
    press("Escape");
    expect(screen.queryByPlaceholderText("Search by name...")).toBeNull();
    expect(spies.onClose).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(screen.getByRole("dialog", { name: "1.jpg" }));
    press("Escape");
    expect(spies.onClose).toHaveBeenCalledTimes(1);
  });

  it("closes the viewer with Esc when the faces, and the box with them, are hidden", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Show faces" }));
    await waitFor(() => expect(document.querySelector("div.border-2.border-white")).toBeTruthy());
    fireEvent.click(document.querySelector("div.border-2.border-white")!);
    await screen.findByPlaceholderText("Search by name...");
    press("d");
    expect(screen.queryByPlaceholderText("Search by name...")).toBeNull();
    press("Escape");
    expect(spies.onClose).toHaveBeenCalledTimes(1);
  });
});
