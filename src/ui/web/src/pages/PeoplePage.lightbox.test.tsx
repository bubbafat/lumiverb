import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";

// The lightbox a cluster opens: which clip, and its Next and Previous (onNavigate).
const shown: { asset_id?: string; onNavigate?: (index: number) => void; hasMore?: boolean } = {};
vi.mock("../components/Lightbox", () => ({
  Lightbox: (props: { asset: { asset_id: string }; onNavigate: (index: number) => void; hasMore?: boolean }) => {
    shown.asset_id = props.asset.asset_id;
    shown.onNavigate = props.onNavigate;
    shown.hasMore = props.hasMore;
    return <div data-testid="lightbox" />;
  },
}));
vi.mock("../api/useAuthenticatedImage", () => ({
  useAuthenticatedImage: () => ({ url: "blob:thumb", isLoading: false, error: null }),
}));

import PeoplePage from "./PeoplePage";

const fetchMock = vi.fn();
let asked: (string | null)[];
// While set, a request for the first page of faces waits for it to be called.
let hold: Promise<void> | null;
let client: QueryClient;

function face(i: number) {
  return { face_id: `face_${i}`, asset_id: `ast_${i}`, bounding_box: null, detection_confidence: 0.9, rel_path: `${i}.jpg` };
}

beforeEach(() => {
  asked = [];
  hold = null;
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  delete shown.asset_id;
  delete shown.onNavigate;
  delete shown.hasMore;
  vi.stubGlobal("fetch", fetchMock);
  // The grid's own loader never sees the end of the page, so only the lightbox asks for more.
  vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
  fetchMock.mockImplementation(async (url: string) => {
    const u = new URL(url, "http://x");
    const path = u.pathname.replace(/^\/v1/, "");
    if (path === "/people") return new Response(JSON.stringify({ items: [], next_cursor: null }));
    if (path === "/faces/clusters") {
      return new Response(JSON.stringify({ clusters: [{ cluster_id: "fc_a", size: 3, faces: [face(1)] }], truncated: false,
        max_cluster_size: 3, computed_at: "2026-10-09T12:00:00+00:00", pending: false }));
    }
    if (path === "/faces/clusters/fc_a/faces") {
      const after = u.searchParams.get("after");
      asked.push(after);
      if (!after && hold) await hold;
      return new Response(JSON.stringify(after === "p2" ? { items: [face(3)], next_cursor: null }
        : { items: [face(1), face(2)], next_cursor: "p2" }));
    }
    return new Response("{}", { status: 404 });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

async function openFace(name: string) {
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <PeoplePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /click to see all/ }));
  fireEvent.click(await screen.findByRole("button", { name }));
}

describe("PeoplePage's lightbox on a cluster's faces, more than one page", () => {
  it("asks for the next page on Next past the last face loaded, and stays open until it's in", async () => {
    await openFace("2.jpg");
    expect(shown.asset_id).toBe("ast_2");
    expect(shown.hasMore).toBe(true);
    act(() => shown.onNavigate!(2)); // Next on the last of the two loaded
    expect(screen.getByTestId("lightbox")).toBeTruthy();
    expect(shown.asset_id).toBe("ast_2");
    await waitFor(() => expect(asked).toEqual([null, "p2"]));
    await screen.findByRole("button", { name: "3.jpg" }); // the page is in
    expect(shown.asset_id).toBe("ast_2"); // still where it was
    act(() => shown.onNavigate!(2));
    expect(shown.asset_id).toBe("ast_3");
  });

  it("waits for the faces fetched again (after a tag) before asking for the next page", async () => {
    await openFace("2.jpg");
    let release!: () => void;
    hold = new Promise((r) => { release = r; });
    act(() => { void client.invalidateQueries({ queryKey: ["cluster-faces"] }); }); // as tagging a face does
    await waitFor(() => expect(asked).toEqual([null, null]));
    act(() => shown.onNavigate!(2));
    await new Promise((r) => setTimeout(r, 20));
    expect(asked).toEqual([null, null]); // the next page wasn't asked for, so the new list isn't thrown away
    hold = null;
    release();
    await waitFor(() => expect(client.isFetching()).toBe(0));
    act(() => shown.onNavigate!(2));
    await waitFor(() => expect(asked).toEqual([null, null, "p2"]));
  });
});
