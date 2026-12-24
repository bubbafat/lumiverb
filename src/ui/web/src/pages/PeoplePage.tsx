import { useState, useEffect, useMemo, useRef, useCallback } from "react";
import { Link } from "react-router-dom";
import { useInfiniteQuery, useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Lightbox } from "../components/Lightbox";
import { LoadFailed } from "../components/LoadFailed";
import { clipCount } from "../components/ProjectUsageList";
import { clipOfFace, clock, isVideoFace } from "../lib/faceMoments";
import {
  listPeople,
  getClusters,
  listClusterFaces,
  nameCluster,
  dismissCluster,
  deletePerson,
  getNearestPeople,
  searchPeople,
  CLUSTER_SORTS,
} from "../api/client";
import type { PersonItem, ClusterItem, ClusterSort, PersonFaceItem } from "../api/client";
import { useAuthenticatedImage } from "../api/useAuthenticatedImage";
import { useFaceCrop } from "../api/useFaceCrop";
import { useLocalStorage } from "../lib/useLocalStorage";
import { useCanEdit, useCanEditClips } from "../lib/useCanEdit";
import { THUMBNAIL } from "../lib/names";
import { usePageTitle } from "../lib/pageTitle";
import { useNotice } from "../lib/useNotice";
import { useOpenPhoto } from "../lib/useOpenPhoto";
import { useSearchParamsBatched } from "../lib/useSearchParamsBatched";

const SORT_LABELS: Record<ClusterSort, string> = {
  size_desc: "Largest first",
  size_asc: "Smallest first",
  newest: "Newest",
};

const isClusterSort = (value: unknown): value is ClusterSort =>
  (CLUSTER_SORTS as readonly unknown[]).includes(value);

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

function PersonCard({ person }: { person: PersonItem }) {
  // Their face: the crop of their representative face. The clip's still only
  // when there's no crop (it can show others too: a video's shows its first moment).
  const crop = useFaceCrop(person.representative_face_id ?? "");
  const hasCrop = !!crop.url;
  const still = useAuthenticatedImage(
    person.representative_asset_id ?? "",
    THUMBNAIL,
    { enabled: !!person.representative_asset_id && !hasCrop && !crop.isLoading },
  );
  const url = crop.url ?? still.url;
  const isLoading = crop.isLoading || (!hasCrop && still.isLoading);

  return (
    <Link
      to={`/people/${person.person_id}`}
      className="group flex flex-col items-center gap-2 rounded-xl bg-gray-800/50 p-4 transition-colors hover:bg-gray-700/50"
    >
      <div className="h-24 w-24 overflow-hidden rounded-full bg-gray-700">
        {isLoading ? (
          <div className="h-full w-full animate-pulse bg-gray-600" />
        ) : url ? (
          <img
            src={url}
            alt={person.display_name}
            className="h-full w-full object-cover"
          />
        ) : (
          <div className="flex h-full w-full items-center justify-center text-2xl text-gray-500">
            {person.display_name.charAt(0).toUpperCase()}
          </div>
        )}
      </div>
      <span className="text-sm font-medium text-gray-200 group-hover:text-white">
        {person.display_name}
      </span>
      <span className="text-xs text-gray-500">
        {clipCount(person.face_count)}
      </span>
    </Link>
  );
}

function ClusterFaceThumbnail({ face, onClick }: { face: PersonFaceItem; onClick?: () => void }) {
  // Prefer server-generated face crop; fall back to full asset thumbnail with bounding box overlay
  const crop = useFaceCrop(face.face_id);
  const hasCrop = !!crop.url;
  const fallback = useAuthenticatedImage(face.asset_id, THUMBNAIL, { enabled: !hasCrop && !crop.isLoading });

  const url = crop.url ?? fallback.url;
  const isLoading = crop.isLoading || (!hasCrop && fallback.isLoading);
  const box = face.bounding_box;

  return (
    <button
      type="button"
      data-asset-id={face.asset_id}
      onClick={onClick}
      className={`relative aspect-square overflow-hidden rounded-lg bg-gray-800 w-full focus:outline-hidden focus:ring-2 focus:ring-indigo-500 ${hasCrop ? "ring-2 ring-red-500/60" : ""}`}
    >
      {isLoading ? (
        <div className="h-full w-full animate-pulse bg-gray-700" />
      ) : url ? (
        <>
          <img src={url} alt={face.rel_path ?? ""} className="h-full w-full object-cover" />
          {isVideoFace(face) && (
            <span className="absolute bottom-1 left-1 rounded-sm bg-black/70 px-1 text-[10px] text-white"
                  title={face.frame_ms != null ? `Seen at ${clock(face.frame_ms)}` : undefined}>
              ▶{face.frame_ms != null ? ` ${clock(face.frame_ms)}` : ""}
            </span>
          )}
          {/* If showing full thumbnail (no crop), overlay bounding box in red to highlight the clustered face */}
          {!hasCrop && box && !isVideoFace(face) && (
            <div
              className="absolute border-2 border-red-500 rounded-sm pointer-events-none"
              style={{
                left: `${box.x * 100}%`,
                top: `${box.y * 100}%`,
                width: `${box.w * 100}%`,
                height: `${box.h * 100}%`,
              }}
            />
          )}
        </>
      ) : (
        <div className="flex h-full w-full items-center justify-center text-gray-600 text-xs">
          No image
        </div>
      )}
    </button>
  );
}

/** A group's faces, a page at a time: its card lists them, and the viewer steps through them. */
function useClusterFaces(clusterId: string | undefined, enabled: boolean, staleTime?: number) {
  return useInfiniteQuery({
    queryKey: ["cluster-faces", clusterId],
    queryFn: ({ pageParam }) => listClusterFaces(clusterId!, pageParam, 50),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled,
    ...(staleTime !== undefined ? { staleTime } : {}),
  });
}

/** A face opened in the viewer, and where it was opened from. */
interface OpenedFace {
  face: PersonFaceItem;
  clusterId: string;
  /** The faces its card showed. */
  faces: PersonFaceItem[];
  /** The card was showing the whole group: there may be more than those. */
  whole: boolean;
  card: HTMLElement | null;
}

/**
 * The viewer on a group's faces, with its photo in the address (lib/useOpenPhoto). The page's, not the card's: the
 * server leaves a group out once one of its faces is tagged, until it groups them again, and the viewer goes on through
 * the rest.
 */
function useFaceViewer(pageEl: HTMLElement | null) {
  const notice = useNotice();
  const [opened, setOpened] = useState<OpenedFace | null>(null);
  // What its card has already asked for.
  const whole = useClusterFaces(opened?.clusterId, !!opened?.whole, Infinity);
  const facesFetching = whole.isFetching; // read while drawing (see PersonDetailPage)
  const cardFaces = opened?.faces;
  const faces = useMemo(
    () => (opened?.whole && whole.data?.pages.flatMap((p) => p.items)) || cardFaces || [],
    [opened?.whole, whole.data, cardFaces],
  );
  // The clips they're in: a video's face opens it at the moment it's from.
  const photos = useMemo(() => faces.map(clipOfFace), [faces]);
  const openPhoto = useOpenPhoto({
    address: useSearchParamsBatched(),
    photos,
    hasMore: !!opened?.whole && whole.hasNextPage,
    gridEl: opened?.card?.isConnected ? opened.card : pageEl,
    say: notice.say,
  });
  const { photo } = openPhoto;
  // The face it's about: the one opened or stepped to, while its photo is the one shown.
  const face = opened && opened.face.asset_id === photo?.asset_id ? opened.face : undefined;
  const at = face ? faces.findIndex((f) => f.face_id === face.face_id) : -1;

  const openFace = (from: OpenedFace) => {
    setOpened(from);
    openPhoto.open(clipOfFace(from.face));
  };

  const ui = (
    <>
      {photo && (
        <Lightbox
          asset={photo}
          assets={openPhoto.photos}
          at={at >= 0 ? at : undefined}
          hasMore={openPhoto.hasMore}
          onClose={openPhoto.close}
          onNavigate={(i) => {
            // Near the end of the faces loaded, the next page; Next past them waits for it. Not while they're
            // fetched again after a tag (see PersonDetailPage).
            if (openPhoto.hasMore && !facesFetching && i >= faces.length - 20) void whole.fetchNextPage();
            const next = faces[i];
            if (!next) return;
            setOpened((o) => o && { ...o, face: next });
            openPhoto.step(photos[i]);
          }}
          highlightFaceId={face?.face_id}
          startAt={face && isVideoFace(face) && face.frame_ms != null ? face.frame_ms / 1000 : undefined}
        />
      )}
      {notice.ui}
    </>
  );
  return { openFace, ui };
}

function ClusterCard({
  cluster,
  people,
  fading,
  onOpenFace,
  onProcessed,
  onDismissStarted,
  onDismissComplete,
}: {
  cluster: ClusterItem;
  people: PersonItem[];
  fading: false | "locked" | "fading";
  onOpenFace: (from: OpenedFace) => void;
  onProcessed: (clusterId: string) => void;
  onDismissStarted: (clusterId: string) => void;
  onDismissComplete: (clusterId: string, personId: string) => void;
}) {
  const [mode, setMode] = useState<"idle" | "name" | "assign">("idle");
  const [expanded, setExpanded] = useState(false);
  const [newName, setNewName] = useState("");
  const [assignSearch, setAssignSearch] = useState("");
  const [searchResults, setSearchResults] = useState<PersonItem[]>([]);
  const [searching, setSearching] = useState(false);

  // Fetch nearest people when assign mode opens
  const nearestQuery = useQuery({
    queryKey: ["nearest-people", cluster.cluster_id],
    queryFn: () => getNearestPeople(cluster.cluster_id, 5),
    enabled: mode === "assign",
    staleTime: Infinity,
  });

  // Debounced search for assign mode
  useEffect(() => {
    if (mode !== "assign" || !assignSearch.trim()) {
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

  const allFacesQuery = useClusterFaces(cluster.cluster_id, expanded);
  const allFaces = allFacesQuery.data?.pages.flatMap((p) => p.items) ?? [];
  const displayFaces = expanded ? allFaces : cluster.faces;
  const cardRef = useRef<HTMLDivElement>(null);

  // Naming, assigning and dismissing clusters need an editor, as on the server.
  const canEdit = useCanEdit();
  // One face goes by its clip's library (Lightbox checks which): here, whether they edit any.
  const canTag = useCanEditClips();

  const nameMutation = useMutation({
    mutationFn: (name: string) =>
      nameCluster(cluster.cluster_id, { displayName: name }),
    onSuccess: () => {
      onProcessed(cluster.cluster_id);
    },
  });

  const assignMutation = useMutation({
    mutationFn: (personId: string) =>
      nameCluster(cluster.cluster_id, { personId, displayName: "" }),
    onSuccess: () => {
      onProcessed(cluster.cluster_id);
    },
  });

  const dismissMutation = useMutation({
    mutationFn: () => {
      onDismissStarted(cluster.cluster_id);
      return dismissCluster(cluster.cluster_id);
    },
    onSuccess: (data) => {
      onDismissComplete(cluster.cluster_id, data.person_id);
    },
  });

  return (
    <div
      ref={cardRef}
      tabIndex={-1}
      className={`rounded-xl border border-gray-700 bg-gray-800/30 p-4 outline-hidden transition-all ${expanded ? "col-span-full" : ""} ${fading === "locked" ? "pointer-events-none grayscale opacity-60 duration-150" : fading === "fading" ? "pointer-events-none scale-95 opacity-0 duration-300" : "opacity-100 duration-300"}`}
    >
      <div className="mb-3 flex items-center justify-between">
        <button
          type="button"
          onClick={() => setExpanded(!expanded)}
          className="text-sm font-medium text-gray-300 hover:text-white"
        >
          {clipCount(cluster.size)}
          {!expanded && cluster.size > cluster.faces.length && (
            <span className="ml-1 text-xs text-gray-500">— click to see all</span>
          )}
          {expanded && (
            <span className="ml-1 text-xs text-gray-500">— click to collapse</span>
          )}
        </button>
      </div>

      {/* Per-face hint — the bulk Name / This is... buttons below tag
          every face in the cluster, but for a heterogeneous cluster
          (e.g. HDBSCAN merged multiple identities) the user wants to
          tag faces individually. Clicking a face crop opens the
          lightbox with the face overlay forced on and the assign
          popover auto-targeted at that exact face. */}
      {canTag && (
        <p className="mb-1 text-xs text-gray-500">
          Click a face to tag it individually.
        </p>
      )}

      {/* Face thumbnails */}
      <div className={`mb-3 grid gap-1.5 ${expanded ? "grid-cols-4 sm:grid-cols-6 md:grid-cols-8 lg:grid-cols-10" : "grid-cols-3"}`}>
        {displayFaces.map((face) => (
          <ClusterFaceThumbnail
            key={face.face_id}
            face={face}
            onClick={() => onOpenFace({
              face, clusterId: cluster.cluster_id, faces: displayFaces, whole: expanded, card: cardRef.current,
            })}
          />
        ))}
        {expanded && allFacesQuery.isLoading && (
          Array.from({ length: 6 }).map((_, i) => (
            <div key={`skel-${i}`} className="aspect-square animate-pulse rounded-lg bg-gray-700" />
          ))
        )}
      </div>

      {expanded && (
        <InfiniteScrollSentinel
          hasNextPage={allFacesQuery.hasNextPage}
          isFetchingNextPage={allFacesQuery.isFetchingNextPage}
          fetchNextPage={allFacesQuery.fetchNextPage}
        />
      )}

      {/* Actions — these all operate on the *entire* cluster. The
          per-face path is the face-crop click handler above; these
          buttons are for clusters that really are one person. */}
      {mode === "idle" && canEdit && (
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setMode("name")}
            className="flex-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
            title={`Name all ${cluster.size} faces in this cluster as one person`}
          >
            Name all {cluster.size}
          </button>
          {people.length > 0 && (
            <button
              type="button"
              onClick={() => setMode("assign")}
              className="flex-1 rounded-lg border border-gray-600 px-3 py-1.5 text-xs font-medium text-gray-300 hover:bg-gray-700"
              title={`Merge all ${cluster.size} faces into an existing person`}
            >
              All {cluster.size} are...
            </button>
          )}
          <button
            type="button"
            onClick={() => dismissMutation.mutate()}
            disabled={dismissMutation.isPending}
            className="rounded-lg border border-gray-600 px-3 py-1.5 text-xs font-medium text-gray-400 hover:text-red-400 hover:border-red-800"
            title="Dismiss — hide this cluster permanently"
          >
            {dismissMutation.isPending ? "..." : "Dismiss"}
          </button>
        </div>
      )}

      {mode === "name" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (newName.trim()) nameMutation.mutate(newName.trim());
          }}
          className="flex flex-wrap gap-2"
        >
          <input
            type="text"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Enter name..."
            // An input keeps its own width unless told otherwise, which pushed
            // Save and Cancel out of the card; in a narrow one they wrap below.
            className="min-w-32 flex-1 rounded-lg border border-gray-600 bg-gray-800 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-hidden"
            autoFocus
          />
          <button
            type="submit"
            disabled={nameMutation.isPending || !newName.trim()}
            className="shrink-0 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {nameMutation.isPending ? "..." : "Save"}
          </button>
          <button
            type="button"
            onClick={() => { setMode("idle"); setNewName(""); }}
            className="shrink-0 rounded-lg border border-gray-600 px-2 py-1.5 text-xs text-gray-400 hover:text-white"
          >
            Cancel
          </button>
        </form>
      )}

      {mode === "assign" && (
        <div className="space-y-2">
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
                  onClick={() => assignMutation.mutate(np.person_id)}
                  disabled={assignMutation.isPending}
                  className="rounded-lg bg-gray-700 px-2.5 py-1 text-xs text-gray-200 hover:bg-indigo-600 hover:text-white disabled:opacity-50 transition-colors"
                >
                  {np.display_name} <span className="text-gray-500">({np.face_count})</span>
                </button>
              ))}
            </div>
          )}
          {/* Search for more */}
          <div className="flex flex-wrap gap-2">
            <div className="relative min-w-32 flex-1">
              <input
                type="text"
                value={assignSearch}
                onChange={(e) => setAssignSearch(e.target.value)}
                placeholder="Search by name..."
                className="w-full rounded-lg border border-gray-600 bg-gray-800 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-hidden"
                autoFocus
              />
              {assignSearch.trim() && searchResults.length > 0 && (
                <div className="absolute left-0 right-0 top-full z-10 mt-1 max-h-40 overflow-y-auto rounded-lg border border-gray-600 bg-gray-800 shadow-lg">
                  {searchResults.map((p) => (
                    <button
                      key={p.person_id}
                      type="button"
                      onClick={() => assignMutation.mutate(p.person_id)}
                      disabled={assignMutation.isPending}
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
              type="button"
              onClick={() => { setMode("idle"); setAssignSearch(""); setSearchResults([]); }}
              className="shrink-0 rounded-lg border border-gray-600 px-2 py-1.5 text-xs text-gray-400 hover:text-white"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {(nameMutation.isError || assignMutation.isError || dismissMutation.isError) && (
        <p className="mt-2 text-xs text-red-400">
          {(nameMutation.error || assignMutation.error || dismissMutation.error)?.message ?? "Failed"}
        </p>
      )}
    </div>
  );
}

export default function PeoplePage() {
  usePageTitle("People");
  const canEdit = useCanEdit();
  const queryClient = useQueryClient();
  const [pageEl, setPageEl] = useState<HTMLDivElement | null>(null);
  const faceViewer = useFaceViewer(pageEl);
  const [clustersExpanded, setClustersExpanded] = useState(true);
  const [minClusterSize, setMinClusterSize] = useState(2);
  // Remembered per viewer; one it doesn't know is the default.
  const [storedSort, setStoredSort] = useLocalStorage<unknown>("lv_cluster_sort", "size_desc");
  const sort: ClusterSort = isClusterSort(storedSort) ? storedSort : "size_desc";
  // Track removed cluster ids for optimistic updates — prevents
  // named/dismissed clusters from re-appearing until next manual refresh.
  const [removedIndices, setRemovedIndices] = useState<Set<string>>(new Set());
  // Track clusters currently fading out: "locked" (desaturated) → "fading" (fade out) → removed
  const [fadingIndices, setFadingIndices] = useState<Map<string, "locked" | "fading">>(new Map());
  // Undo state for dismissed clusters — personId is null until API responds
  const [undoState, setUndoState] = useState<{ clusterId: string; personId: string | null; timer: ReturnType<typeof setTimeout> } | null>(null);

  const peopleQuery = useInfiniteQuery({
    queryKey: ["people"],
    queryFn: ({ pageParam }) => listPeople(pageParam, 50),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });

  const clustersQuery = useQuery({
    queryKey: ["face-clusters", sort],
    queryFn: () => getClusters(sort, 50, 6, 1),
    // No auto-refetch — only refetch on explicit user action.
    // This prevents clusters from shuffling while the user is naming/dismissing.
    refetchOnWindowFocus: false,
    refetchOnMount: true,
    staleTime: Infinity,
  });

  const people = peopleQuery.data?.pages.flatMap((p) => p.items) ?? [];
  const allClusters = clustersQuery.data?.clusters ?? [];
  const truncated = clustersQuery.data?.truncated ?? false;
  const maxClusterSize = clustersQuery.data?.max_cluster_size ?? 0;

  // Filter out removed clusters, then apply the min size filter (client-side, no re-fetch)
  const remaining = useMemo(
    () => allClusters.filter((c) => !removedIndices.has(c.cluster_id)),
    [allClusters, removedIndices],
  );
  const clusters = useMemo(() => remaining.filter((c) => c.size >= minClusterSize), [remaining, minClusterSize]);

  // Auto-refresh when all clusters have been dismissed/named (not merely
  // hidden by the min size)
  useEffect(() => {
    if (allClusters.length > 0 && remaining.length === 0 && removedIndices.size > 0) {
      queryClient.refetchQueries({ queryKey: ["face-clusters"] }).then(() => {
        setRemovedIndices(new Set());
        setFadingIndices(new Map());
      });
    }
  }, [allClusters.length, remaining.length, removedIndices.size, queryClient]);

  const startFadeSequence = useCallback((clusterId: string) => {
    // Phase 1: lock (desaturated, disabled) for 400ms
    setFadingIndices((prev) => new Map(prev).set(clusterId, "locked"));
    setTimeout(() => {
      // Phase 2: fade out over 300ms
      setFadingIndices((prev) => new Map(prev).set(clusterId, "fading"));
      setTimeout(() => {
        // Phase 3: remove from DOM
        setFadingIndices((prev) => { const next = new Map(prev); next.delete(clusterId); return next; });
        setRemovedIndices((prev) => new Set(prev).add(clusterId));
      }, 300);
    }, 400);
  }, []);

  const handleClusterProcessed = useCallback((clusterId: string) => {
    startFadeSequence(clusterId);
    queryClient.invalidateQueries({ queryKey: ["people"] });
  }, [queryClient, startFadeSequence]);

  const handleDismissStarted = useCallback((clusterId: string) => {
    startFadeSequence(clusterId);
    if (undoState) clearTimeout(undoState.timer);
    const timer = setTimeout(() => setUndoState(null), 5000);
    setUndoState({ clusterId, personId: null, timer });
  }, [startFadeSequence, undoState]);

  const handleDismissComplete = useCallback((clusterId: string, personId: string) => {
    // Fill in the personId so undo becomes available
    setUndoState((prev) => prev && prev.clusterId === clusterId ? { ...prev, personId } : prev);
    queryClient.invalidateQueries({ queryKey: ["people"] });
  }, [queryClient]);

  const handleUndo = useCallback(async () => {
    if (!undoState || !undoState.personId) return;
    clearTimeout(undoState.timer);
    try {
      await deletePerson(undoState.personId);
      // Re-add the cluster to view and mark clusters dirty for next refresh
      setRemovedIndices((prev) => { const next = new Set(prev); next.delete(undoState.clusterId); return next; });
      queryClient.invalidateQueries({ queryKey: ["people"] });
    } catch { /* ignore */ }
    setUndoState(null);
  }, [undoState, queryClient]);

  // Another order is another load: nothing kept from this one (removed,
  // fading, undo, a card's faces or nearest people) carries over.
  const handleSortChange = useCallback((next: ClusterSort) => {
    if (undoState) { clearTimeout(undoState.timer); setUndoState(null); }
    queryClient.removeQueries({ queryKey: ["face-clusters"] });
    queryClient.removeQueries({ queryKey: ["cluster-faces"] });
    queryClient.removeQueries({ queryKey: ["nearest-people"] });
    setRemovedIndices(new Set());
    setFadingIndices(new Map());
    setStoredSort(next);
  }, [queryClient, undoState, setStoredSort]);

  const handleRefreshClusters = useCallback(async () => {
    if (undoState) { clearTimeout(undoState.timer); setUndoState(null); }
    await queryClient.refetchQueries({ queryKey: ["face-clusters"] });
    setRemovedIndices(new Set());
    setFadingIndices(new Map());
  }, [queryClient, undoState]);

  return (
    <div ref={setPageEl} tabIndex={-1} className="mx-auto max-w-6xl px-4 py-8 outline-hidden">
      <div className="mb-6 flex items-center justify-between">
        <h1 className="text-2xl font-bold text-white">People</h1>
        <Link to="/people/dismissed" className="text-xs text-gray-400 hover:text-gray-200">
          Dismissed
        </Link>
      </div>

      {peopleQuery.isError && !peopleQuery.data ? (
        <LoadFailed
          what="the people"
          error={peopleQuery.error}
          onRetry={() => {
            void peopleQuery.refetch();
            if (clustersQuery.isError) void clustersQuery.refetch();
          }}
        />
      ) : clustersQuery.isError && !clustersQuery.data && (
        <LoadFailed what="the unnamed faces" error={clustersQuery.error} onRetry={() => void clustersQuery.refetch()} />
      )}

      {people.length === 0 && peopleQuery.data && remaining.length === 0 && (
        <p className="text-sm text-gray-500">
          No named people yet.
          {canEdit && " Use face clustering below to identify and name people in your photos and videos."}
        </p>
      )}

      {people.length > 0 && (
        <div className="mb-8 grid grid-cols-3 gap-4 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6">
          {people.map((person) => (
            <PersonCard key={person.person_id} person={person} />
          ))}
        </div>
      )}

      <InfiniteScrollSentinel
        hasNextPage={peopleQuery.hasNextPage}
        isFetchingNextPage={peopleQuery.isFetchingNextPage}
        fetchNextPage={peopleQuery.fetchNextPage}
      />

      {/* Unnamed clusters: shown while any are left, even when the min size
          hides them all, so the slider is there to move back */}
      {(remaining.length > 0 || clustersQuery.isLoading || clustersQuery.isFetching) && (
        <div className="mt-4">
          <div className="mb-4 flex items-center gap-3">
            <button
              type="button"
              onClick={() => setClustersExpanded(!clustersExpanded)}
              className="flex items-center gap-2 text-lg font-semibold text-gray-200 hover:text-white"
            >
              <svg
                className={`h-4 w-4 transition-transform ${clustersExpanded ? "rotate-90" : ""}`}
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
              >
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
              </svg>
              Unnamed clusters
              {!clustersQuery.isLoading && (
                <span className="text-sm font-normal text-gray-500">
                  ({clusters.reduce((sum, c) => sum + c.size, 0)} faces in {clusters.length} clusters)
                </span>
              )}
            </button>
            {clustersQuery.isFetching ? (
              <span className="text-xs text-gray-500">loading…</span>
            ) : clustersQuery.data?.pending ? (
              <span
                className="text-xs text-gray-500"
                title={clustersQuery.data.computed_at ? `Grouped ${new Date(clustersQuery.data.computed_at).toLocaleString()}` : undefined}
              >
                Updating
              </span>
            ) : null}
            {removedIndices.size > 0 && !clustersQuery.isFetching && (
              <button
                type="button"
                onClick={handleRefreshClusters}
                className="text-xs text-indigo-400 hover:text-indigo-300"
              >
                Refresh clusters
              </button>
            )}
          </div>

          {clustersExpanded && (
            <>
              <div className="mb-4 flex flex-wrap items-center gap-x-6 gap-y-3">
                <div>
                  <label htmlFor="cluster-sort" className="sr-only">
                    Sort clusters
                  </label>
                  <select
                    id="cluster-sort"
                    value={sort}
                    onChange={(e) => isClusterSort(e.target.value) && handleSortChange(e.target.value)}
                    className="rounded-lg border border-gray-700 bg-gray-800 px-2 py-1 text-xs text-gray-200"
                  >
                    {CLUSTER_SORTS.map((s) => (
                      <option key={s} value={s}>
                        {SORT_LABELS[s]}
                      </option>
                    ))}
                  </select>
                </div>
                {maxClusterSize > 1 && (
                  <div className="flex items-center gap-3">
                    <label htmlFor="cluster-size-slider" className="text-xs text-gray-400 whitespace-nowrap">
                      Min faces
                    </label>
                    <input
                      id="cluster-size-slider"
                      type="range"
                      min={1}
                      max={maxClusterSize}
                      value={minClusterSize}
                      onChange={(e) => setMinClusterSize(Number(e.target.value))}
                      className="h-1.5 w-40 cursor-pointer appearance-none rounded-full bg-gray-700 accent-indigo-500"
                    />
                    <span className="text-xs tabular-nums text-gray-400">{minClusterSize}</span>
                  </div>
                )}
              </div>
              {truncated && (
                <p className="mb-4 text-xs text-yellow-500">
                  Showing top clusters.{canEdit && " Name the largest clusters first to see more."}
                </p>
              )}
              {clustersQuery.isLoading ? (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
                  {Array.from({ length: 4 }).map((_, i) => (
                    <div key={i} className="h-48 animate-pulse rounded-xl bg-gray-800/50" />
                  ))}
                </div>
              ) : clusters.length === 0 ? (
                <p className="text-sm text-gray-500">
                  No clusters with {minClusterSize} or more faces. Move the slider left to see smaller ones.
                </p>
              ) : (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
                  {clusters.map((cluster) => (
                    <ClusterCard
                      key={cluster.cluster_id}
                      cluster={cluster}
                      people={people}
                      fading={fadingIndices.get(cluster.cluster_id) ?? false}
                      onOpenFace={faceViewer.openFace}
                      onProcessed={handleClusterProcessed}
                      onDismissStarted={handleDismissStarted}
                      onDismissComplete={handleDismissComplete}
                    />
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      )}

      {peopleQuery.isLoading && (
        <div className="grid grid-cols-3 gap-4 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6">
          {Array.from({ length: 12 }).map((_, i) => (
            <div key={i} className="flex flex-col items-center gap-2 rounded-xl bg-gray-800/50 p-4">
              <div className="h-24 w-24 animate-pulse rounded-full bg-gray-700" />
              <div className="h-4 w-16 animate-pulse rounded-sm bg-gray-700" />
            </div>
          ))}
        </div>
      )}

      {/* Undo dismiss toast */}
      {undoState && (
        <div className="fixed bottom-6 left-1/2 z-50 -translate-x-1/2 animate-fade-in rounded-lg border border-gray-600 bg-gray-800 px-4 py-2.5 shadow-lg">
          <span className="text-sm text-gray-200">Cluster dismissed.</span>
          <button
            type="button"
            onClick={handleUndo}
            disabled={!undoState.personId}
            className="ml-3 text-sm font-medium text-indigo-400 hover:text-indigo-300 disabled:text-gray-500"
          >
            Undo
          </button>
        </div>
      )}

      {faceViewer.ui}
    </div>
  );
}
