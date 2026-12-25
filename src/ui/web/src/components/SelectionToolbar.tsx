import type { ReactNode } from "react";
import { loadNextPage, type NextPage } from "../lib/useLoadMore";
import type { UseSelectionReturn } from "../lib/useSelection";

interface SelectionToolbarProps {
  selection: Pick<UseSelectionReturn, "count" | "clear" | "picking">;
  /** The list the clips are picked from. */
  list: NextPage;
  /** What can be done with them. */
  children: ReactNode;
}

/** How many clips are picked, and what can be done with them: nothing while the rest of a day picked whole is on its
 * way, so nothing is done to a part of it. When the rest can't be loaded it says so. */
export function SelectionToolbar({ selection: { count, clear, picking }, list, children }: SelectionToolbarProps) {
  if (count === 0) return null;
  const failed = picking !== null && list.isFetchNextPageError && !list.isFetchingNextPage;
  const waiting = picking !== null && !failed;

  return (
    // On phones, clear of the bottom nav (4rem plus the home-indicator inset).
    // w-max: pinned at left-1/2, the box would otherwise only get the right
    // half of the screen and squeeze every label onto two lines.
    <div className="fixed bottom-safe-offset-20 left-1/2 z-40 w-max max-w-[calc(100vw-1rem)] -translate-x-1/2 md:bottom-6 sideways:bottom-safe-offset-12">
      <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-2 whitespace-nowrap rounded-xl border border-gray-700 bg-gray-900/95 px-4 py-2.5 shadow-2xl backdrop-blur-xs">
        <span className="text-sm font-medium text-gray-300">
          {waiting ? `Selecting… ${count}` : `${count} selected`}
        </span>
        {failed && (
          <span role="alert" className="flex items-center gap-2 text-xs text-red-400">
            The rest of the day didn't load.
            <button type="button" onClick={() => loadNextPage(list)} className="font-medium text-indigo-300 hover:text-indigo-200">
              Try again
            </button>
          </span>
        )}
        <div className="h-4 w-px bg-gray-700" />
        <fieldset disabled={waiting} className="contents disabled:*:opacity-50">{children}</fieldset>
        <div className="h-4 w-px bg-gray-700" />
        <button
          type="button"
          onClick={clear}
          className="rounded-lg px-2 py-1 text-xs text-gray-500 transition-colors hover:bg-gray-800 hover:text-gray-300"
        >
          Clear
        </button>
      </div>
    </div>
  );
}
