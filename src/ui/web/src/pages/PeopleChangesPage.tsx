import { Link } from "react-router-dom";
import { useInfiniteQuery } from "@tanstack/react-query";
import { listPeopleChanges } from "../api/client";
import { LoadFailed } from "../components/LoadFailed";
import { formatDate, timeAgo } from "../lib/format";
import { usePageTitle } from "../lib/pageTitle";
import { useCanEdit, useRole } from "../lib/useCanEdit";
import { changeText, faceCount, usePeopleChanges } from "../lib/usePeopleChanges";

/** What was done to people, each with an Undo: merged, deleted, and groups named, added to someone or dismissed. */
export default function PeopleChangesPage() {
  usePageTitle("Recent changes to people");
  const canEdit = useCanEdit();
  const role = useRole();
  const { undo, busy, ui } = usePeopleChanges();
  const changesQuery = useInfiniteQuery({
    queryKey: ["people-changes"],
    queryFn: ({ pageParam }) => listPeopleChanges(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled: canEdit,
    staleTime: 0,
  });
  const changes = changesQuery.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className="mx-auto max-w-3xl px-4 py-8">
      <div className="mb-2 flex items-center gap-4">
        <Link to="/people" className="text-gray-400 hover:text-white" aria-label="Back to people">
          <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
          </svg>
        </Link>
        <h1 className="text-2xl font-bold text-white">Recent changes</h1>
      </div>
      <p className="mb-6 text-sm text-gray-400">
        Undo puts the faces back as they were. A face someone has named since stays as it is. Changes are kept as long as
        the trash.
      </p>

      {role && !canEdit && <p className="text-sm text-gray-500">Only editors and admins can undo changes.</p>}
      {changesQuery.isError && !changesQuery.data && (
        <LoadFailed what="the recent changes" error={changesQuery.error} onRetry={() => void changesQuery.refetch()} />
      )}
      {changesQuery.isLoading && (
        <div className="space-y-3">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="h-16 animate-pulse rounded-xl bg-gray-800/50" />
          ))}
        </div>
      )}
      {changesQuery.data && changes.length === 0 && <p className="text-sm text-gray-500">Nothing to undo.</p>}

      <ul className="space-y-3">
        {changes.map((c) => (
          <li
            key={c.change_id}
            className="flex items-center gap-4 rounded-xl border border-gray-700 bg-gray-800/30 px-4 py-3"
          >
            <div className="min-w-0 flex-1">
              <p className="text-sm text-gray-200 wrap-anywhere">{changeText(c)}</p>
              <p className="text-xs text-gray-500">
                {faceCount(c.faces)} ·{" "}
                <time dateTime={c.made_at} title={formatDate(c.made_at)}>{timeAgo(c.made_at)}</time>
              </p>
            </div>
            <button
              type="button"
              onClick={() => void undo(c.change_id)}
              disabled={busy !== null}
              aria-label={`Undo: ${changeText(c)}`}
              className="shrink-0 rounded-lg border border-gray-600 px-3 py-1.5 text-xs font-medium text-gray-300 hover:bg-gray-700 disabled:opacity-50"
            >
              {busy === c.change_id ? "..." : "Undo"}
            </button>
          </li>
        ))}
      </ul>

      {changesQuery.hasNextPage && (
        <button
          type="button"
          onClick={() => void changesQuery.fetchNextPage()}
          disabled={changesQuery.isFetchingNextPage}
          className="mt-4 text-sm text-indigo-400 hover:text-indigo-300 disabled:opacity-50"
        >
          {changesQuery.isFetchingNextPage ? "Loading…" : "Show more"}
        </button>
      )}
      {ui}
    </div>
  );
}
