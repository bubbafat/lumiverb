import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Lightbox } from "./Lightbox";
import type { AssetPageItem } from "../api/types";

const SRT = "1\n00:00:01,000 --> 00:00:03,000\nMind the step\n";
let srt: string | null = SRT;

vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(async () => ({ role: "viewer" })),
  listLibraries: vi.fn(async () => []),
  getAsset: vi.fn(async (id: string) => ({
    asset_id: id, library_id: "", rel_path: "", media_type: "video", status: "active", duration_sec: 25,
    transcript_srt: srt, transcript_language: "en", ai_tags: [], video_facet: null, note: null,
  })),
  findSimilar: vi.fn(async () => ({ hits: [] })),
  listFaces: vi.fn(async () => ({ faces: [] })),
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:x", isLoading: false, error: null, generating: false }),
}));
vi.mock("../api/usePlayback", () => ({
  usePlayback: () => ({ src: "/v1/stream/t", source: "lumiverb.video.analysis_proxy", whole: true, maxSeconds: null, isLoading: false, renew: () => {}, failed: false }),
}));

// jsdom has no text tracks: a stand-in for each, as a browser gives a <track>.
const modes = new WeakMap<Element, { mode: string }>();
const lists = new WeakMap<Element, EventTarget>();
let files: Blob[] = [];
beforeEach(() => {
  localStorage.clear();
  srt = SRT;
  files = [];
  Object.defineProperty(HTMLTrackElement.prototype, "track", {
    configurable: true,
    get() {
      if (!modes.has(this)) modes.set(this, { mode: "disabled" });
      return modes.get(this);
    },
  });
  Object.defineProperty(HTMLMediaElement.prototype, "textTracks", {
    configurable: true,
    get() {
      if (!lists.has(this)) lists.set(this, new EventTarget());
      return lists.get(this);
    },
  });
  URL.createObjectURL = vi.fn((file: Blob) => `blob:captions-${files.push(file)}`);
  URL.revokeObjectURL = vi.fn();
});
afterEach(cleanup);

const item = (id: string, media_type = "video") => ({ asset_id: id, rel_path: "", media_type, status: "active", face_count: 0 }) as AssetPageItem;

function open(id = "ast_1", props: Partial<Parameters<typeof Lightbox>[0]> = {}) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <Lightbox asset={item(id)} assets={[item(id)]} onClose={() => {}} onNavigate={() => {}} {...props} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
const button = () => screen.findByRole("button", { name: "CC, captions" });
const video = () => document.querySelector("video")!;
const mode = () => document.querySelector("track")!.track.mode;
/** A choice made in the browser's own menu, or by the browser. */
function browserSets(to: TextTrackMode) {
  document.querySelector("track")!.track.mode = to;
  act(() => void video().textTracks.dispatchEvent(new Event("change")));
}

describe("captions", () => {
  it("are off until CC is pressed, then on for the next video too", async () => {
    open();
    const cc = await button();
    expect(cc.getAttribute("aria-pressed")).toBe("false");
    expect(mode()).toBe("disabled");
    fireEvent.click(cc);
    expect(cc.getAttribute("aria-pressed")).toBe("true");
    expect(mode()).toBe("showing");
    cleanup();

    open("ast_2");
    expect((await button()).getAttribute("aria-pressed")).toBe("true");
    expect(mode()).toBe("showing");
  });

  it("are the transcript's words at their times", async () => {
    open();
    await button();
    expect(await files[files.length - 1].text()).toBe("WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nMind the step\n");
    expect(document.querySelector("track")!.srclang).toBe("en");
  });

  it("go on and off with C", async () => {
    open();
    await button();
    fireEvent.keyDown(window, { key: "c" });
    expect(mode()).toBe("showing");
    fireEvent.keyDown(window, { key: "c" });
    expect(mode()).toBe("disabled");
    fireEvent.keyDown(window, { key: "c", metaKey: true }); // Copy
    expect(mode()).toBe("disabled");
  });

  it("aren't offered where nothing is said, and C does nothing there", async () => {
    srt = null;
    open();
    await screen.findByRole("button", { name: "Loop" });
    fireEvent.keyDown(window, { key: "c" });
    expect(screen.queryByRole("button", { name: "CC, captions" })).toBeNull();
    expect(document.querySelector("track")).toBeNull();
    expect(localStorage.getItem("lv_captions")).toBeNull();
  });

  it("a visitor of a public page has them", async () => {
    open("ast_1", { isPublic: true, publicProjectId: "prj_1" });
    fireEvent.click(await button());
    expect(mode()).toBe("showing");
  });

  it("follow the browser's own menu, but not what it picks while a video loads", async () => {
    open();
    const cc = await button();
    browserSets("showing"); // loading still
    expect(cc.getAttribute("aria-pressed")).toBe("false");
    fireEvent.loadedMetadata(video());
    expect(mode()).toBe("disabled");
    browserSets("showing");
    await waitFor(() => expect(cc.getAttribute("aria-pressed")).toBe("true"));
    browserSets("disabled");
    await waitFor(() => expect(cc.getAttribute("aria-pressed")).toBe("false"));
  });
});
