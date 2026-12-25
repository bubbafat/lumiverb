/** A page of a list to ask the API for: what comes after the one before, and how many. */
export interface PageAsked {
  after?: string;
  limit: number;
}

/** The most the API gives at once (MAX_PAGE). */
const MOST = 500;

/**
 * Pages for an infinite query, each twice as long as the one before, up to the API's most. The first is short, so a
 * list shows quickly. The rest are long because React Query, when a list changes, reads every page loaded again, one
 * after another, and scrolling on waits for it: 15,793 clips are 34 requests instead of 158.
 *
 * For grids that draw only what's on screen. The archive and trash draw every clip they have, so theirs stay short.
 */
export function growingPages(first: number) {
  return {
    initialPageParam: { limit: first } as PageAsked,
    getNextPageParam: (last: { next_cursor?: string | null } | undefined, all: readonly unknown[]): PageAsked | undefined =>
      last?.next_cursor ? { after: last.next_cursor, limit: Math.min(MOST, first * 2 ** all.length) } : undefined,
  };
}
