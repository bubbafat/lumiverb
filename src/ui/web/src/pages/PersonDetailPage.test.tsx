import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";

// What the page opens the lightbox with: the clip, and where in a video.
const opened: { asset_id: string; media_type: string; startAt?: number }[] = [];
// And what it was last given: its Next and Previous call onNavigate.
const shown: { props?: { onNavigate: (index: number) => void; hasMore?: boolean } } = {};
vi.mock("../components/Lightbox", () => ({
  Lightbox: (props: { asset: { asset_id: string; media_type: string }; startAt?: number;
                      onNavigate: (index: number) => void; hasMore?: boolean }) => {
    opened.push({ asset_id: props.asset.asset_id, media_type: props.asset.media_type, startAt: props.startAt });
    shown.props = props;
    return <div data-testid="lightbox" />;
  },
}));

import PersonDetailPage from "./PersonDetailPage";

const fetchMock = vi.fn();
let role = "viewer";
const faces = [
  { face_id: "f_photo", asset_id: "ast_photo", bounding_box: null, detection_confidence: 0.9, rel_path: "beach.jpg",
    media_type: "image", frame_ms: null, seen_ms: null },
  { face_id: "f_video", asset_id: "ast_video", bounding_box: null, detection_confidence: 0.9, rel_path: "party.mov",
    media_type: "video", frame_ms: 8_000, seen_ms: [4_000, 8_000, 95_000] },
];

beforeEach(() => {
  opened.length = 0;
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
    if (path === "/people/per_1" && (init?.method === "DELETE" || init?.method === "PATCH")) {
      const doing = init.method === "DELETE" ? "delete" : "rename";
      return new Response(JSON.stringify({ error: { code: "faces_in_other_libraries", details: { faces_elsewhere: 3 },
        message: `3 of this person's faces are in libraries you don't edit, so only an account admin can ${doing} them.` } }),
      { status: 403 });
    }
    if (path === "/people/per_1") {
      return new Response(JSON.stringify({ person_id: "per_1", display_name: "Ada", face_count: 2 }));
    }
    if (path === "/people/per_1/faces") return new Response(JSON.stringify({ items: faces, next_cursor: null }));
    if (path === "/me") return new Response(JSON.stringify({ email: "e@x.y", role }));
    return new Response("{}", { status: 404 });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
  role = "viewer";
});

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/people/per_1"]}>
        <Routes>
          <Route path="/people/:personId" element={<PersonDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("PersonDetailPage", () => {
  it("shows their photos and videos, a video with the moments they're seen", async () => {
    renderPage();
    expect(await screen.findByText("2 clips")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Open beach.jpg" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Play party.mov" })).toBeTruthy();
    const when = screen.getByLabelText("When they're seen in party.mov");
    expect(within(when).getAllByRole("button").map((b) => b.textContent)).toEqual(["0:04–0:08", "1:35"]);
  });

  it("opens a video where they're shown, or at the moment picked", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Play party.mov" }));
    expect(opened[opened.length - 1]).toEqual({ asset_id: "ast_video", media_type: "video", startAt: 8 });
    fireEvent.click(screen.getByRole("button", { name: "1:35" }));
    expect(opened[opened.length - 1]).toEqual({ asset_id: "ast_video", media_type: "video", startAt: 95 });
  });

  it("says why deleting them was refused when some of their faces are in libraries this person doesn't edit", async () => {
    role = "editor";
    vi.stubGlobal("confirm", () => true);
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Delete person" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "3 of this person's faces are in libraries you don't edit, so only an account admin can delete them.");
    expect(screen.getByText("Ada")).toBeTruthy();
  });

  it("says why renaming them was refused when some of their faces are in libraries this person doesn't edit", async () => {
    role = "editor";
    renderPage();
    fireEvent.click(await screen.findByTitle("Click to rename"));
    fireEvent.change(screen.getByDisplayValue("Ada"), { target: { value: "Grace" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "3 of this person's faces are in libraries you don't edit, so only an account admin can rename them.");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByText("Ada")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("opens a photo as a photo", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Open beach.jpg" }));
    expect(opened[opened.length - 1]).toEqual({ asset_id: "ast_photo", media_type: "image", startAt: undefined });
  });
});

describe("PersonDetailPage's lightbox, with more photos than one page", () => {
  const dog = { face_id: "f_dog", asset_id: "ast_dog", bounding_box: null, detection_confidence: 0.9, rel_path: "dog.jpg",
    media_type: "image", frame_ms: null, seen_ms: null };
  let asked: (string | null)[];

  beforeEach(() => {
    asked = [];
    // The grid's own loader never sees the end of the page, so only the lightbox asks for more.
    vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
    const rest = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      const u = new URL(url, "http://x");
      if (u.pathname.endsWith("/people/per_1/faces")) {
        const after = u.searchParams.get("after");
        asked.push(after);
        return new Response(JSON.stringify(after === "p2" ? { items: [dog], next_cursor: null } : { items: faces, next_cursor: "p2" }));
      }
      return rest(url, init);
    });
  });

  it("asks for the next page on Next past the last photo loaded, and stays open until it's in", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Play party.mov" }));
    expect(shown.props?.hasMore).toBe(true);
    act(() => shown.props!.onNavigate(2)); // Next on the last of the two loaded
    expect(screen.getByTestId("lightbox")).toBeTruthy();
    expect(opened[opened.length - 1].asset_id).toBe("ast_video");
    await waitFor(() => expect(asked).toEqual([null, "p2"]));
    await screen.findByRole("button", { name: "Open dog.jpg" }); // the page is in
    expect(opened[opened.length - 1].asset_id).toBe("ast_video"); // still where it was
    act(() => shown.props!.onNavigate(2));
    expect(opened[opened.length - 1]).toEqual({ asset_id: "ast_dog", media_type: "image", startAt: undefined });
  });

  it("asks for the next page before the end is reached", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Open beach.jpg" }));
    act(() => shown.props!.onNavigate(1));
    expect(opened[opened.length - 1].asset_id).toBe("ast_video");
    await waitFor(() => expect(asked).toEqual([null, "p2"]));
  });
});
