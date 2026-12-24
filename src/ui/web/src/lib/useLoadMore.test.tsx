/** A grid's next page: by itself while the screen isn't full, else on a scroll near the end. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import { useLoadMore } from "./useLoadMore";

let resized: () => void;
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class {
    constructor(private tell: () => void) {}
    observe() {
      resized = () => act(this.tell);
      this.tell();
    }
    disconnect() {}
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const SCREEN = 800;
function grid(height: number) {
  const scroller = document.createElement("div");
  let tall = height;
  Object.defineProperty(scroller, "clientHeight", { value: SCREEN, configurable: true });
  Object.defineProperty(scroller, "scrollHeight", { get: () => scroller.clientHeight && Math.max(tall, SCREEN) });
  const fetchNextPage = vi.fn();
  const idle = { data: "page 1", hasNextPage: true, isFetching: false, isFetchingNextPage: false, isFetchNextPageError: false, fetchNextPage };
  const { result, rerender } = renderHook(
    ({ query, height }) => useLoadMore(scroller, query, height), { initialProps: { query: idle, height: tall } });
  return {
    scroller, fetchNextPage, loadMore: () => result.current(),
    now: (change: Partial<typeof idle>, to = tall) => {
      tall = to;
      rerender({ query: { ...idle, ...change }, height: to });
    },
    scroll: (top: number) => {
      scroller.scrollTop = top;
      scroller.dispatchEvent(new Event("scroll"));
    },
  };
}

describe("useLoadMore", () => {
  it("loads pages until the screen is full, one at a time, then waits for a scroll", () => {
    const { fetchNextPage, now, scroll, loadMore } = grid(300);
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
    now({ isFetching: true, isFetchingNextPage: true });
    now({ isFetching: true, isFetchingNextPage: true }, 310);  // the window's width changed meanwhile
    scroll(0);
    loadMore();
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
    now({}, 600);
    expect(fetchNextPage).toHaveBeenCalledTimes(2);
    now({ isFetching: true, isFetchingNextPage: true }, 600);
    now({}, 2000);
    expect(fetchNextPage).toHaveBeenCalledTimes(2);
    scroll(700);
    expect(fetchNextPage).toHaveBeenCalledTimes(2);
    scroll(900);
    expect(fetchNextPage).toHaveBeenCalledTimes(3);
    expect(fetchNextPage).toHaveBeenLastCalledWith({ cancelRefetch: false });
  });

  it("asks again when the window grows taller than what's loaded", () => {
    const { scroller, fetchNextPage } = grid(2000);
    expect(fetchNextPage).not.toHaveBeenCalled();
    Object.defineProperty(scroller, "clientHeight", { value: 1800 });  // only taller: the rows stay as they are
    resized();
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });

  it("asks again when the window grows wider, and the rows get fewer", () => {
    const { fetchNextPage, now } = grid(2000);
    now({}, 1100);
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });

  it("asks again after a page that fitted in the last row", () => {
    const { fetchNextPage, now } = grid(300);
    now({ data: "pages 1 and 2" }, 300);
    expect(fetchNextPage).toHaveBeenCalledTimes(2);
  });

  it("stops at the last page", () => {
    const { fetchNextPage, now, scroll, loadMore } = grid(0);
    now({ hasNextPage: false }, 300);
    scroll(0);
    loadMore();
    expect(fetchNextPage).not.toHaveBeenCalled();
  });

  it("doesn't keep asking after a failure: the next scroll does", () => {
    const { fetchNextPage, now, scroll } = grid(300);
    now({ isFetching: true, isFetchingNextPage: true });
    now({ isFetchNextPageError: true });
    now({ isFetchNextPageError: true }, 310);
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
    scroll(0);
    expect(fetchNextPage).toHaveBeenCalledTimes(2);
  });

  it("waits for a refresh in flight, then looks again", () => {
    const { fetchNextPage, now } = grid(2000);
    now({ isFetching: true }, 300);
    expect(fetchNextPage).not.toHaveBeenCalled();
    now({}, 300);
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });

  it("waits until the grid is measured and shown", () => {
    const { scroller, fetchNextPage, now } = grid(0);
    expect(fetchNextPage).not.toHaveBeenCalled();
    Object.defineProperty(scroller, "clientHeight", { value: 0 });
    resized();
    now({}, 300);
    expect(fetchNextPage).not.toHaveBeenCalled();
    Object.defineProperty(scroller, "clientHeight", { value: SCREEN });
    resized();
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });
});
