import { useCallback, useRef } from "react";
import {
  createSearchParams,
  useSearchParams,
  type NavigateOptions,
  type SetURLSearchParams,
} from "react-router-dom";

/**
 * useSearchParams, except that changes made one after another in one click
 * are all kept, and written to the address once.
 *
 * react-router's setSearchParams hands a function the address as it was at
 * the last render, not as the call before it left it, and each call navigates.
 * So two calls in one click both start from the old address and only the last
 * is kept: setting Camera back to "Any" cleared the model and left the camera
 * on, and "Filter by this camera" kept only the lens. Here every change until
 * the click is over applies to the same copy, and the address is written once,
 * as one history entry: a replace only if every change asked for one.
 */
export function useSearchParamsBatched(): [URLSearchParams, SetURLSearchParams] {
  const [searchParams, setSearchParams] = useSearchParams();
  const latest = useRef({ searchParams, setSearchParams });
  latest.current = { searchParams, setSearchParams };
  const pending = useRef<{ next: URLSearchParams; options: NavigateOptions; replace: boolean } | null>(null);

  const set = useCallback<SetURLSearchParams>((nextInit, navigateOptions) => {
    let batch = pending.current;
    if (batch === null) {
      batch = { next: new URLSearchParams(latest.current.searchParams), options: {}, replace: true };
      pending.current = batch;
      queueMicrotask(() => {
        const done = pending.current;
        pending.current = null;
        if (done) latest.current.setSearchParams(done.next, { ...done.options, replace: done.replace });
      });
    }
    batch.next = createSearchParams(
      typeof nextInit === "function" ? nextInit(new URLSearchParams(batch.next)) : nextInit,
    );
    if (!navigateOptions?.replace) batch.replace = false;
    batch.options = { ...batch.options, ...navigateOptions };
  }, []);

  return [searchParams, set];
}
