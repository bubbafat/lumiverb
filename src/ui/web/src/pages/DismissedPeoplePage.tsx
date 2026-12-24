import { useState, useEffect, useRef, useMemo } from "react";
import { Link } from "react-router-dom";
import { useInfiniteQuery, useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { listDismissedPeople, undismissPerson, getNearestPeopleForPerson, searchPeople, mergePerson } from "../api/client";
import type { PersonItem } from "../api/client";
import { useAuthenticatedImage } from "../api/useAuthenticatedImage";
import { useFaceCrop } from "../api/useFaceCrop";
import { Lightbox } from "../components/Lightbox";
import { LoadFailed } from "../components/LoadFailed";
import { clipCount } from "../components/ProjectUsageList";
import { useCanEdit } from "../lib/useCanEdit";
import { THUMBNAIL } from "../lib/names";
import { usePageTitle } from "../lib/pageTitle";
import { clipToOpen } from "../lib/clipToOpen";
import { useOpenPhoto } from "../lib/useOpenPhoto";
import { usePeopleChanges, type MadeChange } from "../lib/usePeopleChanges";
import { useSearchParamsBatched } from "../lib/useSearchParamsBatched";

/** The photo a person is shown by, as the viewer takes it. */
const photoOf = (person: PersonItem) => ({
  ...clipToOpen({ asset_id: person.representative_asset_id ?? "", rel_path: "", media_type: "image" }), face_count: 1,
});

function DismissedPersonCard({
  person,
  onOpen,
  onRestored,
}: {
  person: PersonItem;
  /** Opens the photo they're shown by. */
  onOpen: () => void;
  onRestored: (made: MadeChange) => void;
}) {
  const [mode, setMode] = useState<"idle" | "naming">("idle");
  const [newName, setNewName] = useState("");
  const [assignSearch, setAssignSearch] = useState("");
  const [searchResults, setSearchResults] = useState<PersonItem[]>([]);
  const [searching, setSearching] = useState(false);
  const crop = useFaceCrop(person.representative_face_id ?? "");
  const hasCrop = !!crop.url;
  const fallback = useAuthenticatedImage(
    person.representative_asset_id ?? "",
    THUMBNAIL,
    { enabled: !hasCrop && !crop.isLoading && !!person.representative_asset_id },
  );
  const imgUrl = crop.url ?? fallback.url;
  const imgLoading = crop.isLoading || (!hasCrop && fallback.isLoading);

  const nearestQuery = useQuery({
    queryKey: ["nearest-people-person", person.person_id],
    queryFn: () => getNearestPeopleForPerson(person.person_id, 5),
    enabled: mode === "naming",
    staleTime: Infinity,
  });

  useEffect(() => {
    if (mode !== "naming" || !assignSearch.trim()) {
      setSearchResults([]);
      return;
    }
    setSearching(true);
    const timer = setTimeout(async () => {
      try {
        const res = await searchPeople(assignSearch.trim());
        setSearchResults(res.items);
      } catch { /* ignore */ }
      setSearching(false);
    }, 250);
    return () => clearTimeout(timer);
  }, [assignSearch, mode]);

  // Restoring (and merging) people needs an editor, as on the server.
  const canEdit = useCanEdit();

  // Restore as new name (no existing person to merge into)
  const restoreMutation = useMutation({
    mutationFn: (displayName: string) => undismissPerson(person.person_id, displayName),
    onSuccess: (r) => onRestored({ text: `Named the group ${r.display_name}.`, changeId: null }),
  });

  // Their faces given to someone already named: one request, so it's done whole or not at all.
  const mergeIntoMutation = useMutation({
    mutationFn: (targetPersonId: string) => mergePerson(targetPersonId, person.person_id),
    onSuccess: (into) => onRestored({ text: `Added the group to ${into.display_name}.`, changeId: into.change_id }),
  });

  return (
    <div className="flex items-center gap-4 rounded-xl border border-gray-700 bg-gray-800/30 p-4">
      <button
        type="button"
        data-asset-id={person.representative_asset_id}
        onClick={() => person.representative_asset_id && onOpen()}
        className="h-16 w-16 shrink-0 overflow-hidden rounded-full bg-gray-700 focus:outline-hidden focus:ring-2 focus:ring-indigo-500"
      >
        {imgLoading ? (
          <div className="h-full w-full animate-pulse bg-gray-600" />
        ) : imgUrl ? (
          <img src={imgUrl} alt="" className="h-full w-full object-cover" />
        ) : (
          <div className="flex h-full w-full items-center justify-center text-lg text-gray-500">?</div>
        )}
      </button>

      <div className="flex-1 min-w-0">
        <p className="text-sm text-gray-400">
          {clipCount(person.face_count)}
        </p>
      </div>

      {mode === "naming" ? (
        <div className="flex-1 space-y-2">
          {/* Top 5 nearest suggestions */}
          {nearestQuery.isLoading && (
            <div className="flex gap-2">
              {Array.from({ length: 3 }).map((_, i) => (
                <div key={i} className="h-7 w-20 animate-pulse rounded-lg bg-gray-700" />
              ))}
            </div>
          )}
          {nearestQuery.data && nearestQuery.data.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {nearestQuery.data.map((np) => (
                <button
                  key={np.person_id}
                  type="button"
                  onClick={() => mergeIntoMutation.mutate(np.person_id)}
                  disabled={mergeIntoMutation.isPending || restoreMutation.isPending}
                  className="rounded-lg bg-gray-700 px-2.5 py-1 text-xs text-gray-200 hover:bg-indigo-600 hover:text-white disabled:opacity-50 transition-colors"
                >
                  {np.display_name} <span className="text-gray-500">({np.face_count})</span>
                </button>
              ))}
            </div>
          )}
          {/* New name or search */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (newName.trim()) restoreMutation.mutate(newName.trim());
            }}
            className="flex gap-2"
          >
            <div className="relative flex-1">
              <input
                type="text"
                value={newName}
                onChange={(e) => { setNewName(e.target.value); setAssignSearch(e.target.value); }}
                placeholder="New name or search..."
                className="w-full rounded-lg border border-gray-600 bg-gray-800 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-hidden"
                autoFocus
              />
              {assignSearch.trim() && searchResults.length > 0 && (
                <div className="absolute left-0 right-0 top-full z-10 mt-1 max-h-40 overflow-y-auto rounded-lg border border-gray-600 bg-gray-800 shadow-lg">
                  {searchResults.map((p) => (
                    <button
                      key={p.person_id}
                      type="button"
                      onClick={() => mergeIntoMutation.mutate(p.person_id)}
                      disabled={mergeIntoMutation.isPending || restoreMutation.isPending}
                      className="block w-full px-3 py-1.5 text-left text-xs text-gray-200 hover:bg-indigo-600 hover:text-white disabled:opacity-50"
                    >
                      {p.display_name} <span className="text-gray-500">({p.face_count})</span>
                    </button>
                  ))}
                </div>
              )}
              {assignSearch.trim() && searching && (
                <div className="absolute right-2 top-1/2 -translate-y-1/2">
                  <div className="h-3 w-3 animate-spin rounded-full border border-gray-600 border-t-white" />
                </div>
              )}
            </div>
            <button
              type="submit"
              disabled={restoreMutation.isPending || !newName.trim()}
              className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {restoreMutation.isPending ? "..." : "Restore"}
            </button>
            <button
              type="button"
              onClick={() => { setMode("idle"); setNewName(""); setAssignSearch(""); setSearchResults([]); }}
              className="text-xs text-gray-400 hover:text-white"
            >
              Cancel
            </button>
          </form>
          {(restoreMutation.isError || mergeIntoMutation.isError) && (
            <p className="text-xs text-red-400">{(restoreMutation.error || mergeIntoMutation.error)?.message ?? "Failed"}</p>
          )}
        </div>
      ) : canEdit ? (
        <button
          type="button"
          onClick={() => setMode("naming")}
          className="rounded-lg border border-gray-600 px-3 py-1.5 text-xs font-medium text-gray-300 hover:bg-gray-700"
        >
          Restore &amp; Name
        </button>
      ) : null}
    </div>
  );
}

function InfiniteScrollSentinel({
  hasNextPage,
  isFetchingNextPage,
  fetchNextPage,
}: {
  hasNextPage?: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!hasNextPage || isFetchingNextPage) return;
    const el = ref.current;
    if (!el) return;

    const observer = new IntersectionObserver(
      ([entry]) => { if (entry.isIntersecting) fetchNextPage(); },
      { rootMargin: "200px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);

  if (!hasNextPage) return null;

  return (
    <div ref={ref} className="mt-4 flex justify-center py-4">
      {isFetchingNextPage && (
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-gray-600 border-t-white" />
      )}
    </div>
  );
}

export default function DismissedPeoplePage() {
  usePageTitle("Dismissed people");
  const queryClient = useQueryClient();

  const dismissedQuery = useInfiniteQuery({
    queryKey: ["dismissed-people"],
    queryFn: ({ pageParam }) => listDismissedPeople(pageParam, 50),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });

  const people = dismissedQuery.data?.pages.flatMap((p) => p.items) ?? [];

  const changes = usePeopleChanges();
  const handleRestored = (made: MadeChange) => {
    changes.made(made);
    queryClient.invalidateQueries({ queryKey: ["dismissed-people"] });
    queryClient.invalidateQueries({ queryKey: ["people"] });
    queryClient.invalidateQueries({ queryKey: ["face-clusters"] });
  };

  // The open photo, in the address (lib/useOpenPhoto): on its own, about the person it was opened from.
  const [listEl, setListEl] = useState<HTMLDivElement | null>(null);
  const [opened, setOpened] = useState<PersonItem | null>(null);
  const photos = useMemo(() => (opened ? [photoOf(opened)] : []), [opened]);
  const openPhoto = useOpenPhoto({
    address: useSearchParamsBatched(), photos, hasMore: false, gridEl: listEl, say: changes.say,
  });
  const about = opened?.representative_asset_id === openPhoto.photo?.asset_id ? opened?.representative_face_id : null;

  return (
    <div className="mx-auto max-w-3xl px-4 py-8">
      <div className="mb-6 flex items-center gap-4">
        <Link
          to="/people"
          className="text-gray-400 hover:text-white"
          aria-label="Back to people"
        >
          <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
          </svg>
        </Link>
        <h1 className="text-2xl font-bold text-white">Dismissed People</h1>
      </div>

      {dismissedQuery.isError && !dismissedQuery.data && (
        <LoadFailed what="the dismissed people" error={dismissedQuery.error} onRetry={() => void dismissedQuery.refetch()} />
      )}
      {people.length === 0 && dismissedQuery.data && (
        <p className="text-sm text-gray-500">No dismissed people.</p>
      )}

      <div ref={setListEl} tabIndex={-1} className="space-y-3 outline-hidden">
        {people.map((person) => (
          <DismissedPersonCard
            key={person.person_id}
            person={person}
            onOpen={() => {
              setOpened(person);
              openPhoto.open(photoOf(person));
            }}
            onRestored={handleRestored}
          />
        ))}
      </div>

      <InfiniteScrollSentinel
        hasNextPage={dismissedQuery.hasNextPage}
        isFetchingNextPage={dismissedQuery.isFetchingNextPage}
        fetchNextPage={dismissedQuery.fetchNextPage}
      />

      {dismissedQuery.isLoading && (
        <div className="space-y-3">
          {Array.from({ length: 5 }).map((_, i) => (
            <div key={i} className="h-20 animate-pulse rounded-xl bg-gray-800/50" />
          ))}
        </div>
      )}

      {openPhoto.photo && (
        <Lightbox
          asset={openPhoto.photo}
          assets={openPhoto.photos}
          onClose={openPhoto.close}
          onNavigate={() => {}}
          highlightFaceId={about ?? undefined}
        />
      )}
      {changes.ui}
    </div>
  );
}
