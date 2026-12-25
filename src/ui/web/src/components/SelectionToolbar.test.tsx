import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { Picking } from "../lib/useSelection";
import { SelectionToolbar } from "./SelectionToolbar";

afterEach(cleanup);

const remove = vi.fn();
const clear = vi.fn();
const fetchNextPage = vi.fn();

function show({ picking = null, loading = false, failed = false }: { picking?: Picking | null; loading?: boolean; failed?: boolean }) {
  render(
    <SelectionToolbar
      selection={{ count: 1, clear, picking }}
      list={{ hasNextPage: true, isFetching: loading, isFetchingNextPage: loading, isFetchNextPageError: failed, fetchNextPage }}
    >
      <button type="button" onClick={remove}>Remove from project</button>
    </SelectionToolbar>,
  );
}

function toolbar() {
  show({});
  return screen.getByText("1 selected").closest(".fixed") as HTMLElement;
}

describe("SelectionToolbar", () => {
  it("sits above the phone's bottom bar instead of under it", () => {
    // Both are pinned to the bottom; at bottom-6 the bar covered the toolbar.
    const classes = toolbar().className.split(/\s+/);
    expect(classes).toContain("bottom-safe-offset-20");
    expect(classes).toContain("md:bottom-6");
    expect(classes).not.toContain("bottom-6");
  });

  it("wraps whole buttons onto a second line rather than hiding them", () => {
    // Scrolling sideways hid "Add to project" past the edge of a phone.
    const bar = toolbar();
    expect(bar.className.split(/\s+/)).toContain("w-max");
    expect(bar.className.split(/\s+/)).toContain("max-w-[calc(100vw-1rem)]");
    const row = bar.firstElementChild as HTMLElement;
    const classes = row.className.split(/\s+/);
    expect(classes).toEqual(expect.arrayContaining(["flex-wrap", "whitespace-nowrap"]));
    expect(classes).not.toContain("overflow-x-auto");
  });

  const day = { day: "Friday, May 1, 2026", had: new Set(["a"]) };

  it("does nothing to a part of a day while the rest of it loads, but lets go of it", () => {
    show({ picking: day, loading: true });
    expect(screen.getByText("Selecting… 1")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Remove from project" }).matches(":disabled")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(clear).toHaveBeenCalled();
  });

  it("says when the rest of the day didn't load, and tries again", () => {
    show({ picking: day, failed: true });
    expect(screen.getByRole("alert").textContent).toContain("The rest didn't load.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(fetchNextPage).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove from project" })); // what it says is what it does it to
    expect(remove).toHaveBeenCalled();
  });

  it("says nothing of a page that didn't load when no day is being picked", () => {
    show({ failed: true });
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
