/**
 * Changes to the address made one after another in one click are all kept,
 * and written once. With a real router: a mocked one is how the October bug
 * (a click that changes two filters keeps only the second) slipped through.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { BrowserRouter, useLocation, useNavigate, useSearchParams, type SetURLSearchParams } from "react-router-dom";
import { useSearchParamsBatched } from "./useSearchParamsBatched";
import browseView from "../components/BrowseView.tsx?raw";
import allPhotosPage from "../pages/AllPhotosPage.tsx?raw";
import browsePage from "../pages/BrowsePage.tsx?raw";
import useBrowseAddress from "./useBrowseAddress.ts?raw";
import main from "../main.tsx?raw";

// As the browse pages' handleSetFilter does it: drop the type's "f", then add the new value.
function setFilter(set: SetURLSearchParams, type: string, value: string | null, replace = false) {
  set((prev) => {
    const next = new URLSearchParams(prev);
    const existing = next.getAll("f");
    next.delete("f");
    for (const raw of existing) if (raw.slice(0, raw.indexOf(":")) !== type) next.append("f", raw);
    if (value) next.append("f", `${type}:${value}`);
    return next;
  }, { replace });
}

// The page's setter, for changes made outside a click.
let grabbed: SetURLSearchParams = () => {};

function Page({ hook }: { hook: () => [URLSearchParams, SetURLSearchParams] }) {
  const [, set] = hook();
  grabbed = set;
  const { pathname, search, key, state } = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output data-testid="search">{decodeURIComponent(search)}</output>
      <output data-testid="where">{pathname}</output>
      <output data-testid="key">{key}</output>
      <output data-testid="state">{JSON.stringify(state)}</output>
      {/* Typed search marks its entry; a filter in the same click doesn't */}
      <button onClick={() => { set((p) => { p.set("q", "boat"); return p; }, { state: { searchRun: "r1" } }); set((p) => { p.set("a", "1"); return p; }, { state: { searchRun: "r1" } }); }}>both marked</button>
      <button onClick={() => { set((p) => { p.set("q", "boat"); return p; }, { state: { searchRun: "r1" } }); setFilter(set, "media", "video"); }}>marked then filter</button>
      <button onClick={() => { setFilter(set, "media", "video"); set((p) => { p.set("q", "boat"); return p; }, { state: { searchRun: "r1" } }); }}>filter then marked</button>
      <button onClick={() => { set((p) => { p.set("a", "1"); return p; }, { state: null }); set((p) => { p.set("q", "boat"); return p; }, { state: { searchRun: "r1" } }); }}>none then marked</button>
      <button onClick={() => { setFilter(set, "media", "video"); navigate("/elsewhere"); }}>video then leave</button>
      <button onClick={() => { setFilter(set, "iso", "100", true); setFilter(set, "media", "video"); }}>replace then push</button>
      <button onClick={() => {
        try { set(() => { throw new Error("broken change"); }); } catch { /* the page's own error */ }
      }}>broken</button>
      {/* FilterBar's camera select set back to "Any" */}
      <button onClick={() => { setFilter(set, "camera_make", null); setFilter(set, "camera_model", null); }}>any camera</button>
      {/* The Lightbox's "Filter by this camera" */}
      <button onClick={() => { setFilter(set, "camera_make", "Sony"); setFilter(set, "camera_model", "A7"); setFilter(set, "lens", "50mm"); }}>this camera</button>
      <button onClick={() => { setFilter(set, "iso", "100", true); setFilter(set, "aperture", "2.8", true); }}>replace both</button>
      <button onClick={() => set(new URLSearchParams())}>clear</button>
      <button onClick={() => { set(new URLSearchParams()); setFilter(set, "media", "video"); }}>clear then video</button>
    </>
  );
}

function open(at: string, hook: () => [URLSearchParams, SetURLSearchParams] = useSearchParamsBatched) {
  window.history.pushState(null, "", at);
  render(<BrowserRouter><Page hook={hook} /></BrowserRouter>);
}

async function click(name: string) {
  await act(async () => { fireEvent.click(screen.getByText(name)); });
}

const shown = () => screen.getByTestId("search").textContent;

beforeEach(() => window.history.replaceState(null, "", "/"));
afterEach(cleanup);

describe("useSearchParamsBatched", () => {
  it("react-router's own setSearchParams keeps only the last of a click's changes (why this exists)", async () => {
    open("/?f=camera_make:Sony&f=camera_model:A7", useSearchParams);
    await click("any camera");
    expect(shown()).toBe("?f=camera_make:Sony");  // the camera stays on
  });

  it("keeps every change of one click: Camera back to Any clears both", async () => {
    open("/?f=camera_make:Sony&f=camera_model:A7&f=media:image");
    await click("any camera");
    expect(shown()).toBe("?f=media:image");
  });

  it("keeps every change of one click: Filter by this camera sets all three", async () => {
    open("/");
    await click("this camera");
    expect(shown()).toBe("?f=camera_make:Sony&f=camera_model:A7&f=lens:50mm");
  });

  it("writes a click's changes as one history entry, so Back undoes the click", async () => {
    open("/?f=media:image");
    const before = window.history.length;
    await click("this camera");
    expect(window.history.length).toBe(before + 1);
    await act(async () => {
      const popped = new Promise((r) => window.addEventListener("popstate", r, { once: true }));
      window.history.back();
      await popped;
    });
    expect(shown()).toBe("?f=media:image");
  });

  it("replaces the entry when every change asks to", async () => {
    open("/?f=media:image");
    const before = window.history.length;
    await click("replace both");
    expect(window.history.length).toBe(before);
    expect(shown()).toBe("?f=media:image&f=iso:100&f=aperture:2.8");
  });

  it("applies a whole new address and later changes in order", async () => {
    open("/?f=camera_make:Sony&q=boat");
    await click("clear then video");
    expect(shown()).toBe("?f=media:video");
    await click("clear");
    expect(shown()).toBe("");
  });

  it("pushes one entry when only some changes ask to replace", async () => {
    open("/?f=media:image");
    const before = window.history.length;
    await click("replace then push");
    expect(window.history.length).toBe(before + 1);
    expect(shown()).toBe("?f=iso:100&f=media:video");
  });

  it("starts a change made after a write, before the page draws again, from what was written", async () => {
    open("/");
    await act(async () => {
      setFilter(grabbed, "media", "video");
      await Promise.resolve();  // the first change is written...
      await Promise.resolve();
      setFilter(grabbed, "iso", "100");  // ...and the page hasn't drawn it yet
    });
    expect(shown()).toBe("?f=media:video&f=iso:100");
  });

  it("forgets what it wrote once the address moves on before the page draws it", async () => {
    open("/?f=media:image");
    await act(async () => {
      setFilter(grabbed, "media", "video");
      await Promise.resolve();  // written, not drawn yet...
      await Promise.resolve();
      window.history.pushState(null, "", "/elsewhere?f=media:image");  // ...and the address moves on
      setFilter(grabbed, "iso", "100");
    });
    expect(shown()).toBe("?f=media:image&f=iso:100");
  });

  it("writes nothing when the same click leaves for another page", async () => {
    open("/?f=media:image");
    await click("video then leave");
    expect(screen.getByTestId("where").textContent).toBe("/elsewhere");
    expect(shown()).toBe("");
  });

  it("writes nothing for a change that throws", async () => {
    open("/?f=media:image");
    const key = screen.getByTestId("key").textContent;
    await click("broken");
    expect(screen.getByTestId("key").textContent).toBe(key);
    expect(shown()).toBe("?f=media:image");
  });

  it("starts the next click from the address the last one left", async () => {
    open("/");
    await click("this camera");
    await click("any camera");
    expect(shown()).toBe("?f=lens:50mm");
  });

  it("keeps the entry's state when every change of the click gives it", async () => {
    open("/");
    await click("both marked");
    expect(screen.getByTestId("state").textContent).toBe('{"searchRun":"r1"}');
  });

  it("drops the entry's state when any change of the click gives none, whichever comes first", async () => {
    open("/");
    await click("marked then filter");
    expect(shown()).toBe("?q=boat&f=media:video");
    expect(screen.getByTestId("state").textContent).toBe("null");
    await click("filter then marked");
    expect(screen.getByTestId("state").textContent).toBe("null");
    await click("none then marked");
    expect(screen.getByTestId("state").textContent).toBe("null");
  });

  it("is what the browse pages use, once each, never react-router's own", () => {
    expect(useBrowseAddress).toContain("= useSearchParamsBatched();");
    for (const [page, source] of [["BrowsePage", browsePage], ["AllPhotosPage", allPhotosPage]]) {
      expect(source.match(/= useBrowseAddress\(\);/g), page).toHaveLength(1);
      expect(source, page).not.toMatch(/\buseSearchParams/);
    }
    // Handed the page's: one of its own would write the address apart from it.
    expect(browseView).not.toMatch(/\buseSearchParams|= useBrowseAddress/);
    // It relies on the address changing as soon as the router navigates, as BrowserRouter's does.
    expect(main).toContain("<BrowserRouter>");
    expect(main).not.toMatch(/createBrowserRouter|RouterProvider/);
  });
});
