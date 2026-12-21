/** A page that can't be drawn: a message in its place, never a blank screen, and a way on from it. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { useEffect } from "react";
import AppShell from "./AppShell";
import { ErrorBoundary } from "./ErrorBoundary";

vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  getApiKey: () => "test-key",
  getCurrentUser: vi.fn(async () => ({ user_id: "u1", email: "owner@example.com", role: "editor" })),
  listLibraries: vi.fn(async () => []),
  listSavedViews: vi.fn(async () => ({ items: [] })),
}));

let thrown: unknown; // what the broken page throws; null once it's mended
let opened = 0; // how many times the good page was made anew

function Broken() {
  if (thrown !== null) throw thrown;
  return <p>Mended</p>;
}

function Good() {
  useEffect(() => { opened += 1; }, []);
  return (
    <>
      <p>A good page</p>
      <Link to="/good?f=media:video">Videos</Link>
    </>
  );
}

function app(at: string) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="/" element={<AppShell />}>
            <Route path="projects" element={<Broken />} />
            <Route path="browse" element={<Good />} />
            <Route path="good" element={<Good />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const theirs = (name: string) => screen.getAllByRole("link", { name })[0]; // the sidebar's (the bottom bar has them too)

beforeEach(() => {
  thrown = new TypeError("gps is not a number");
  opened = 0;
  vi.spyOn(console, "error").mockImplementation(() => {}); // React says each crash there
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("a page that can't be drawn", () => {
  it("says so in its place, with the error to copy, and leaves the way to the other pages", async () => {
    app("/projects");
    expect(screen.getByRole("alert").textContent).toContain("Something went wrong on this page");
    expect(screen.getByRole("alert").textContent).toContain("TypeError: gps is not a number");
    expect(screen.getByRole("alert").textContent).toMatch(/In:\s+at Broken/);
    fireEvent.click(theirs("All photos"));
    expect(await screen.findByText("A good page")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("is tried once when it's come to from a good page", async () => {
    const caught = vi.spyOn(ErrorBoundary.prototype, "componentDidCatch");
    app("/browse");
    fireEvent.click((await screen.findAllByRole("link", { name: "Projects" }))[0]);
    expect((await screen.findByRole("alert")).textContent).toContain("gps is not a number");
    expect(caught).toHaveBeenCalledTimes(1);
  });

  it("is tried again when its own link is tapped", async () => {
    app("/projects");
    expect(screen.getByRole("alert")).toBeTruthy();
    thrown = null;
    fireEvent.click((await screen.findAllByRole("link", { name: "Projects" }))[0]);
    expect(await screen.findByText("Mended")).toBeTruthy();
  });

  it("has a plain link to the start page, for one that breaks each time it's loaded", () => {
    app("/projects");
    const start = screen.getByRole("link", { name: "Go to the start page" });
    expect(start.getAttribute("href")).toBe("/");
    expect(fireEvent.click(start)).toBe(true); // the browser's to follow: the router's own links stop it
    expect(screen.getByRole("button", { name: "Reload the page" })).toBeTruthy();
  });

  it("never makes a good page anew as its address changes", async () => {
    app("/good");
    fireEvent.click(screen.getByRole("link", { name: "Videos" }));
    await screen.findByText("A good page");
    expect(opened).toBe(1);
  });
});

describe("what was thrown", () => {
  const unsayable = { toString() { throw new Error("no"); } };
  const quiet = Object.assign(new TypeError("draw"), { stack: "draw@app.js:1" }); // as Safari's
  it.each([
    ["a word", "boom", "boom"],
    ["nothing", undefined, "undefined"],
    ["what can't be put into words", unsayable, "Unknown error"],
    ["an object with no way to be text", Object.create(null), "Unknown error"],
    ["an error whose stack leaves out what it says", quiet, "TypeError: draw\ndraw@app.js:1"],
  ])("can be %s", (_, what, said) => {
    thrown = what;
    render(<ErrorBoundary wholeScreen><Broken /></ErrorBoundary>);
    expect(screen.getByRole("alert").textContent).toContain(said);
  });
});
