import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import LibraryFacesSection from "./LibraryFacesSection";

const fetchMock = vi.fn();
let role = "admin";
let finds: boolean | undefined = true;
let found = 0;
let named = 0;
const sent: { method: string; path: string; body: unknown }[] = [];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function library() {
  return { library_id: "lib_1", name: "Trips", root_path: "/t", is_public: false, role,
           ...(finds === undefined ? {} : { find_faces: finds }) };
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
    sent.push({ method, path, body });
    if (path === "/libraries/lib_1" && method === "GET") return json(library());
    if (path === "/libraries/lib_1" && method === "PATCH") {
      const { find_faces: on, remove_faces: remove } = body as { find_faces: boolean; remove_faces?: boolean };
      if (!on && found > 0 && !remove) {
        return json({ error: { code: "faces_exist", message: "Turning Find faces off removes…",
                               details: { found, named } } }, 409);
      }
      finds = on;
      if (!on) found = named = 0;
      return json(library());
    }
    return json({}, 404);
  });
});

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  role = "admin";
  finds = true;
  found = 0;
  named = 0;
  sent.length = 0;
});

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <LibraryFacesSection libraryId="lib_1" />
    </QueryClientProvider>,
  );
}

const patches = () => sent.filter((s) => s.method === "PATCH").map((s) => s.body);
const box = () => screen.getByRole("checkbox", { name: "Find faces" }) as HTMLInputElement;

describe("LibraryFacesSection", () => {
  it("is on unless turned off, and turns off without a question when no face was found", async () => {
    renderSection();
    expect(((await screen.findByRole("checkbox", { name: "Find faces" })) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(box());
    await waitFor(() => expect(patches()).toEqual([{ find_faces: false }]));
    await waitFor(() => expect(box().checked).toBe(false));
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(box());
    await waitFor(() => expect(patches()).toEqual([{ find_faces: false }, { find_faces: true }]));
  });

  it("says what turning it off removes, with a help link, and removes the faces on yes", async () => {
    found = 1234;
    named = 56;
    renderSection();
    fireEvent.click(await screen.findByRole("checkbox", { name: "Find faces" }));
    const asked = await screen.findByRole("alert");
    expect(asked.textContent).toContain("removes the 1,234 faces found in this library, 56 of them named.");
    expect(screen.getByRole("link", { name: "What's removed" }).getAttribute("href"))
      .toBe("https://docs.lumiverb.io/people.html#turning-faces-off-for-one-library");
    expect(finds).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Remove faces" }));
    await waitFor(() => expect(patches()).toEqual([{ find_faces: false }, { find_faces: false, remove_faces: true }]));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(box().checked).toBe(false);
  });

  it("keeps it on when the question is cancelled, sending nothing more", async () => {
    found = 1;
    renderSection();
    fireEvent.click(await screen.findByRole("checkbox", { name: "Find faces" }));
    expect((await screen.findByRole("alert")).textContent).toContain("removes the 1 face found in this library.");
    fireEvent.click(screen.getByRole("button", { name: "Keep it on" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(patches()).toEqual([{ find_faces: false }]);
    expect(box().checked).toBe(true);
  });

  it("shows someone who doesn't run the library whether it's on, with nothing to change", async () => {
    role = "editor";
    finds = false;
    renderSection();
    expect(await screen.findByText("Find faces: Off")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("isn't shown by a server from before it was each library's", async () => {
    finds = undefined;
    const { container } = renderSection();
    await waitFor(() => expect(sent.some((s) => s.path === "/libraries/lib_1")).toBe(true));
    expect(container.textContent).toBe("");
  });
});
