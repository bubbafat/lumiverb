import { ApiError, searchRefusal } from "../api/client";

/** How long a search the server was too busy for waits before its second try: what the server asks for (the
 * answer's Retry-After, src/server/search/at_once.py). */
const BUSY_WAIT_MS = 2000;

/** Not a search the server refused for what it is (client.ts searchRefusal): asking again may get another answer. */
const worthAsking = (error: unknown) => searchRefusal(error) === null;
const unlessRefused = (query: { state: { error: unknown } }) => worthAsking(query.state.error);

/** Every query's defaults (main.tsx). A load that failed is tried once more by itself, and again when the tab
 * or the network comes back, but never a search the server refused for what it is: the same words get the
 * same answer, and a search stopped for the time it took would take as long again. It's asked again when its
 * words change, or its page is opened again. */
export const QUERY_DEFAULTS = {
  retry: (failures: number, error: unknown) => failures < 1 && worthAsking(error),
  // react-query's own wait, but for a busy search.
  retryDelay: (failures: number, error: unknown) =>
    error instanceof ApiError && error.code === "search_busy" ? BUSY_WAIT_MS : Math.min(1000 * 2 ** failures, 30_000),
  refetchOnWindowFocus: unlessRefused,
  refetchOnReconnect: unlessRefused,
  staleTime: 30_000,
};
