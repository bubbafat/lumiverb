import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import PeoplePage from "./PeoplePage";

const fetchMock = vi.fn();

function face(i: number) {
  return { face_id: `face_${i}`, asset_id: `ast_${i}`, bounding_box: null, detection_confidence: 0.9, rel_path: `${i}.jpg` };
}

// Clusters of 5 and 3 faces. The largest the server knows of is 9: it was
// named, or is past the clusters sent, so the slider goes further than any shown.
const clusters = {
  clusters: [
    { cluster_id: "fc_a", size: 5, editable: 5, faces: [face(1), face(2)] },
    { cluster_id: "fc_b", size: 3, editable: 3, faces: [face(3)] },
  ],
  truncated: false,
  max_cluster_size: 9,
  computed_at: "2026-10-09T12:00:00+00:00",
  pending: false,
};

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async (url: string) => {
    const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
    if (path === "/people") return new Response(JSON.stringify({ items: [], next_cursor: null }));
    if (path === "/faces/clusters") return new Response(JSON.stringify(clusters));
    return new Response("{}", { status: 404 });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <PeoplePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("PeoplePage clusters", () => {
  it("keeps the slider when no cluster has that many faces, so it can be moved back", async () => {
    renderPage();
    const slider = await screen.findByLabelText("Min faces");
    expect(screen.getByText(/8 faces in 2 clusters/)).toBeTruthy();

    fireEvent.change(slider, { target: { value: "9" } });
    expect(screen.getByLabelText("Min faces")).toBeTruthy();
    expect(screen.getByText(/No clusters with 9 or more faces/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Min faces"), { target: { value: "4" } });
    expect(screen.getByText(/5 faces in 1 clusters/)).toBeTruthy();
  });
});

describe("PeoplePage cluster ids", () => {
  it("names a cluster by its id, not its position", async () => {
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
      if (path === "/people") return new Response(JSON.stringify({ items: [], next_cursor: null }));
      if (path === "/faces/clusters") return new Response(JSON.stringify(clusters));
      if (path === "/me") return new Response(JSON.stringify({ email: "e@x.y", role: "editor" }));
      if (path === "/faces/clusters/fc_b/dismiss" && init?.method === "POST") {
        return new Response(JSON.stringify({ person_id: "p_1" }));
      }
      return new Response("{}", { status: 404 });
    });
    renderPage();
    const dismiss = await screen.findAllByRole("button", { name: /Dismiss/ });
    fireEvent.click(dismiss[1]);
    await vi.waitFor(() =>
      expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/faces/clusters/fc_b/dismiss"))).toBe(true));
  });

  it("says when the groups are being worked out again", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
      if (path === "/people") return new Response(JSON.stringify({ items: [], next_cursor: null }));
      if (path === "/faces/clusters") return new Response(JSON.stringify({ ...clusters, pending: true }));
      return new Response("{}", { status: 404 });
    });
    renderPage();
    expect(await screen.findByText("Updating")).toBeTruthy();
  });
});

describe("PeoplePage cluster order", () => {
  const clusterUrls = () =>
    fetchMock.mock.calls
      .map(([url]) => new URL(url as string, "http://x"))
      .filter((u) => u.pathname.endsWith("/faces/clusters"));

  beforeEach(() => {
    try {
      window.localStorage.clear();
    } catch {
      /* no storage */
    }
  });

  it("asks for the largest first by default", async () => {
    renderPage();
    const select = (await screen.findByLabelText("Sort clusters")) as HTMLSelectElement;
    expect(select.value).toBe("size_desc");
    expect(screen.getByRole("option", { name: "Largest first" })).toBeTruthy();
    expect(clusterUrls()[0].searchParams.get("sort")).toBe("size_desc");
  });

  it("asks again in the order chosen and remembers it", async () => {
    renderPage();
    const select = await screen.findByLabelText("Sort clusters");
    fireEvent.change(select, { target: { value: "size_asc" } });
    await vi.waitFor(() => expect(clusterUrls().map((u) => u.searchParams.get("sort"))).toContain("size_asc"));
    expect(window.localStorage.getItem("lv_cluster_sort")).toBe(JSON.stringify("size_asc"));
  });

  it("starts in the order remembered", async () => {
    window.localStorage.setItem("lv_cluster_sort", JSON.stringify("newest"));
    renderPage();
    const select = (await screen.findByLabelText("Sort clusters")) as HTMLSelectElement;
    expect(select.value).toBe("newest");
    expect(clusterUrls()[0].searchParams.get("sort")).toBe("newest");
  });

  it("ignores an order it doesn't know", async () => {
    window.localStorage.setItem("lv_cluster_sort", JSON.stringify("random"));
    renderPage();
    const select = (await screen.findByLabelText("Sort clusters")) as HTMLSelectElement;
    expect(select.value).toBe("size_desc");
    expect(clusterUrls()[0].searchParams.get("sort")).toBe("size_desc");
  });
});

describe("PeoplePage cluster actions", () => {
  /** What someone who edits the only library sees, or one who only views it (none of the faces are theirs to name). */
  function as(role: string, found: Omit<typeof clusters, "clusters"> & { clusters: object[] } = clusters, ai?: object) {
    const groups = role === "viewer" ? { ...found, clusters: found.clusters.map((c) => ({ ...c, editable: 0 })) } : found;
    fetchMock.mockImplementation(async (url: string) => {
      const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
      if (path === "/me") return new Response(JSON.stringify({ user_id: "u", email: "e", role }));
      if (path === "/people") return new Response(JSON.stringify({ items: [], next_cursor: null }));
      if (path === "/libraries") return new Response(JSON.stringify([{ library_id: "lib_1", name: "Footage", role }]));
      if (path === "/faces/clusters") return new Response(JSON.stringify(groups));
      if (path === "/ai" && ai) return new Response(JSON.stringify(ai));
      return new Response("{}", { status: 404 });
    });
  }

  it("shows naming and dismissing to an editor", async () => {
    as("editor");
    renderPage();
    expect(await screen.findByText("Name all 5")).toBeTruthy();
    expect(screen.getAllByText("Dismiss").length).toBeGreaterThan(0);
  });

  it("says how many of a group naming it takes, when the others are in libraries they only view", async () => {
    as("editor", { ...clusters, clusters: [{ ...clusters.clusters[0], editable: 2 }, { ...clusters.clusters[1], editable: 0 }] });
    renderPage();
    expect((await screen.findByText("Name 2 of 5")).title).toBe("Name the 2 faces in libraries you edit as one person");
    expect(screen.queryByText(/^Name all/)).toBeNull();
    expect(screen.getAllByRole("button", { name: /^Dismiss/ }).map((b) => b.textContent)).toEqual(["Dismiss 2 of 5"]); // none of the other group is theirs
  });

  it("hides them from a viewer: the server would refuse", async () => {
    as("viewer");
    renderPage();
    await screen.findByLabelText("Min faces");
    await new Promise((r) => setTimeout(r, 50)); // the role has arrived by now
    expect(screen.queryByText("Name all 5")).toBeNull();
    expect(screen.queryByText("Dismiss")).toBeNull();
    expect(screen.queryByText(/Click a face to tag it/)).toBeNull();
  });

  it("asks an editor to name people, and only tells a viewer what's there", async () => {
    for (const role of ["editor", "viewer"]) {
      as(role, { ...clusters, truncated: true });
      const page = renderPage();
      await screen.findByText(/Showing top clusters\./);
      await new Promise((r) => setTimeout(r, 50)); // the role has arrived by now
      expect(screen.queryByText(/Name the largest clusters first/) !== null).toBe(role === "editor");
      page.unmount();
      as(role, { ...clusters, clusters: [] });
      const empty = renderPage();
      await screen.findByText(/No named people yet\./);
      await new Promise((r) => setTimeout(r, 50));
      expect(screen.queryByText(/Use face clustering below/) !== null).toBe(role === "editor");
      empty.unmount();
    }
  });

  it("says faces wait for the license where there are none yet, to those who'd look for them", async () => {
    for (const role of ["editor", "viewer"]) {
      as(role, { ...clusters, clusters: [] }, { machines: [], jobs: [{ job: "faces", license: { title: "InsightFace's license", accepted: false } }] });
      const page = renderPage();
      await screen.findByText(/No named people yet\./);
      await new Promise((r) => setTimeout(r, 50));
      const link = screen.queryByRole("link", { name: "Settings → AI" });
      expect(link?.getAttribute("href") ?? null).toBe(role === "editor" ? "/settings/ai" : null);
      expect(screen.queryByText(/Use face clustering below/)).toBeNull();
      page.unmount();
    }
  });
});
