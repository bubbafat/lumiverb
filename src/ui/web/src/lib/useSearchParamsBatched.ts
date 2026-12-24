import { useCallback, useRef } from "react";
import {
  createSearchParams,
  useSearchParams,
  type NavigateOptions,
  type SetURLSearchParams,
} from "react-router-dom";

type Batch = { next: URLSearchParams; options: NavigateOptions; replace: boolean; everyState: boolean; from: string };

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
 * as one history entry: a replace only if every change asked for one, and with
 * a history state only if every change gave one (typed search marks its own
 * entries; a filter changed in the same click makes the entry not only its).
 *
 * A change after that write but before the page draws again starts from what
 * was written, not from the address the last render had. A click that also
 * leaves for another page writes nothing here: the new page's address stays.
 *
 * Both rely on the address changing as soon as the router is told to navigate,
 * as BrowserRouter does (src/main.tsx). A data router (createBrowserRouter)
 * navigates later, and would need another look here.
 */
// A write is settled once a render has its address, or the address has moved
// on (Back, a link) before then.
function settled(written: { params: URLSearchParams; href: string }, rendered: URLSearchParams): boolean {
  return rendered.toString() === written.params.toString() || window.location.href !== written.href;
}

export function useSearchParamsBatched(): [URLSearchParams, SetURLSearchParams] {
  const [searchParams, setSearchParams] = useSearchParams();
  const latest = useRef({ searchParams, setSearchParams });
  // What the last batch wrote, until a render has it or the address moves on.
  const written = useRef<{ params: URLSearchParams; href: string } | null>(null);
  if (written.current && settled(written.current, searchParams)) written.current = null;
  latest.current = { searchParams, setSearchParams };
  const pending = useRef<Batch | null>(null);

  const set = useCallback<SetURLSearchParams>((nextInit, navigateOptions) => {
    if (written.current && settled(written.current, latest.current.searchParams)) written.current = null;
    const base = pending.current?.next ?? written.current?.params ?? latest.current.searchParams;
    // Worked out before anything is queued: a change that throws leaves nothing to write.
    const next = createSearchParams(typeof nextInit === "function" ? nextInit(new URLSearchParams(base)) : nextInit);
    let batch = pending.current;
    if (batch === null) {
      batch = { next, options: {}, replace: true, everyState: true, from: window.location.href };
      pending.current = batch;
      queueMicrotask(() => {
        const done = pending.current;
        pending.current = null;
        if (!done || window.location.href !== done.from) return;
        const { state, ...options } = done.options;
        latest.current.setSearchParams(done.next, { ...options, ...(done.everyState ? { state } : {}), replace: done.replace });
        written.current = { params: done.next, href: window.location.href };
      });
    } else {
      batch.next = next;
    }
    if (!navigateOptions?.replace) batch.replace = false;
    if (navigateOptions?.state === undefined || navigateOptions.state === null) batch.everyState = false;
    for (const [key, value] of Object.entries(navigateOptions ?? {})) {
      if (value !== undefined) (batch.options as Record<string, unknown>)[key] = value;
    }
  }, []);

  return [searchParams, set];
}
