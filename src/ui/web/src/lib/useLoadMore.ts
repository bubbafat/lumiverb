import { useCallback, useEffect, useRef, useState } from "react";

/** What a list's infinite query says about its next page. */
export interface NextPage {
  data?: unknown;
  hasNextPage?: boolean;
  isFetching: boolean;
  isFetchingNextPage: boolean;
  isFetchNextPageError: boolean;
  fetchNextPage: (options: { cancelRefetch: boolean }) => unknown;
}

/** Loads a list's next page, if there's one and it isn't on its way. It waits for a refresh in flight instead of
 * cancelling it (the default), which would keep the old pages and lose the refresh. */
export function loadNextPage({ hasNextPage, isFetchingNextPage, fetchNextPage }: NextPage): void {
  if (hasNextPage && !isFetchingNextPage) void fetchNextPage({ cancelRefetch: false });
}

/** Load the next page this many pixels before the end. */
const AHEAD = 400;

/**
 * Loads a grid's next page as its end comes near: on a scroll, and by itself while what's loaded doesn't fill the
 * screen (a tall one, small tiles, or few clips a row), since a page that doesn't scroll would never ask.
 *
 * After a failure it doesn't ask again by itself: the next scroll does.
 *
 * `height` is the grid's own: it looks again when that or the screen's changes, and after each page (one can fit in the
 * last row).
 * Gives back what loads the next page, if there's one and it isn't on its way.
 */
export function useLoadMore(scroller: HTMLElement | null, query: NextPage, height: number): () => void {
  const latest = useRef(query);
  latest.current = query;

  const loadMore = useCallback(() => loadNextPage(latest.current), []);

  const loadIfNearEnd = useCallback(() => {
    if (!scroller) return;
    if (scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < AHEAD) loadMore();
  }, [scroller, loadMore]);

  useEffect(() => {
    if (!scroller) return;
    scroller.addEventListener("scroll", loadIfNearEnd, { passive: true });
    return () => scroller.removeEventListener("scroll", loadIfNearEnd);
  }, [scroller, loadIfNearEnd]);

  const [screen, setScreen] = useState(0);
  useEffect(() => {
    if (!scroller) return;
    const sizes = new ResizeObserver(() => setScreen(scroller.clientHeight));
    sizes.observe(scroller);
    return () => sizes.disconnect();
  }, [scroller]);

  const { data, hasNextPage, isFetching, isFetchNextPageError } = query;
  useEffect(() => {
    if (screen === 0 || height === 0) return;  // not on screen, or not measured yet
    if (hasNextPage && !isFetching && !isFetchNextPageError) loadIfNearEnd();
  }, [screen, data, height, hasNextPage, isFetching, isFetchNextPageError, loadIfNearEnd]);

  return loadMore;
}
