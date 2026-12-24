import { useMemo, useRef, useEffect, useState, useCallback, useLayoutEffect } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useSearchParamsBatched } from "../lib/useSearchParamsBatched";
import { LEAVING, useOpenPhoto, withoutPhoto } from "../lib/useOpenPhoto";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  ApiError,
  getApiKey,
  getFilteredFacets,
  getLibrary,
  getLibraryRevision,
  listDirectories,
  queryAssets,
  searchRefusal,
  getTenantSettings,
} from "../api/client";
import type { QueryItem } from "../api/client";
import { AssetCell } from "../components/AssetCell";
import { ProjectPicker } from "../components/ProjectPicker";
import { SetLocationModal } from "../components/SetLocationModal";
import { Lightbox } from "../components/Lightbox";
import { FilterBar, type SearchWrite } from "../components/FilterBar";
import { SaveSearchAsProjectModal } from "../components/SaveSearchAsProjectModal";
import { SelectionToolbar } from "../components/SelectionToolbar";
import { ZoomControl } from "../components/ZoomControl";
import { DrawerOverlay } from "../components/DrawerOverlay";
import { DirectoryTree } from "../components/DirectoryTree";
import { directoriesKey } from "../lib/directoriesKey";
import type { AssetPageItem, FacetsResponse } from "../api/types";
import { HeartButton, StarPicker, ColorPicker } from "../components/RatingControls";
import { buildSavedQuery, composeDate, composeNear } from "../lib/queryFilter";
import type { LeafFilter } from "../lib/queryFilter";
import { useScrollContainer } from "../context/ScrollContainerContext";
import { groupAssetsByDate } from "../lib/groupByDate";
import { useSelection } from "../lib/useSelection";
import { useCanEdit, useCanEditClips, useIsDemo } from "../lib/useCanEdit";
import { useClipActions } from "../lib/useClipActions";
import { useRatings, type RatingUpdate } from "../lib/useRatings";
import { useRevisionRefresh } from "../lib/useRevisionRefresh";
import { BEST_FIRST, BEST_MORE, searchRows, type GridLayout } from "../lib/bestMatches";
import { useScrollAnchor } from "../lib/useScrollAnchor";
import { NewClipsPill } from "../components/NewClipsPill";
import { useLocalStorage } from "../lib/useLocalStorage";
// parseSearchQuery available for future prefix query support
import type { VirtualRowKind } from "../lib/virtualRows";
import { mediaCount } from "../lib/format";
import { cameFromQuery } from "../lib/cameFrom";
import { usePageTitle } from "../lib/pageTitle";

const PAGE_SIZE = 100;
const ROW_GAP = 4;
const FIXED_GRID_BREAKPOINT = 700; // px — at or below this, use fixed-column grid

const ZOOM_LEVELS = [
  { justifiedHeight: 120, fixedCellWidth: 100 },
  { justifiedHeight: 170, fixedCellWidth: 130 },
  { justifiedHeight: 220, fixedCellWidth: 150 }, // default (index 2)
  { justifiedHeight: 300, fixedCellWidth: 200 },
  { justifiedHeight: 420, fixedCellWidth: 280 },
] as const;

const CELL_ASPECT_RATIO = 1.0;

/** A query's clip as the grid and lightbox take it. */
function pageItem(item: QueryItem): AssetPageItem {
  return {
    asset_id: item.asset_id,
    rel_path: item.rel_path,
    file_size: item.file_size,
    file_mtime: null,
    content_hash: null,
    media_type: item.media_type,
    width: item.width,
    height: item.height,
    taken_at: item.taken_at,
    status: item.status,
    duration_sec: item.duration_sec,
    camera_make: item.camera_make,
    camera_model: item.camera_model,
    iso: item.iso,
    aperture: item.aperture,
    focal_length: item.focal_length,
    focal_length_35mm: item.focal_length_35mm,
    lens_model: item.lens_model,
    flash_fired: item.flash_fired,
    gps_lat: item.gps_lat,
    gps_lon: item.gps_lon,
    // Whether it has faces: the lightbox's faces button, and a video's People.
    face_count: item.face_count,
    created_at: item.created_at,
    changed_at: item.changed_at ?? null,
    search_context: item.search_context,
  };
}

export default function BrowsePage() {
  const { libraryId } = useParams<{ libraryId: string }>();
  const [searchParams, setSearchParams] = useSearchParamsBatched();
  const parentEl = useScrollContainer();
  const isFetchingNextPageRef = useRef(false);
  const hasNextPageRef = useRef(false);
  const [containerWidth, setContainerWidth] = useState(0);
  // The grid's own box, not the scroll container: the page pads the grid,
  // so the scroll container is wider than the rows can be. State, not a
  // ref, because the grid mounts only once there are assets.
  const [gridEl, setGridEl] = useState<HTMLDivElement | null>(null);
  // Opened from a search's best matches: the lightbox steps through them, else through the days.
  const [lightboxFromBest, setLightboxFromBest] = useState(false);
  // A similar video opened at the scene it was found by (seconds); only while that clip is shown.
  const [similarStart, setSimilarStart] = useState<{ assetId: string; startAt: number } | null>(null);
  const [errorDismissed, setErrorDismissed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [zoomLevel, setZoomLevel] = useLocalStorage("lv_grid_zoom", 2);

  // --- Migrate legacy URL params to f= format on mount ---
  useEffect(() => {
    const LEGACY_MAP: Record<string, string> = {
      q: "query", tag: "tag", media_type: "media",
      camera_make: "camera_make", camera_model: "camera_model",
      lens_model: "lens", color: "color", favorite: "favorite",
      has_gps: "has_gps", has_faces: "has_faces", has_exposure: "has_exposure",
      has_rating: "has_rating", has_color: "has_color", person_id: "person",
    };
    const LEGACY_RANGE: Record<string, string> = {
      iso_min: "iso", iso_max: "iso",
      aperture_min: "aperture", aperture_max: "aperture",
      focal_length_min: "focal_length", focal_length_max: "focal_length",
      exposure_min_us: "exposure", exposure_max_us: "exposure",
      star_min: "stars", star_max: "stars",
    };
    const BOOL_YES = new Set(["has_gps", "has_faces", "has_exposure", "has_rating", "has_color", "favorite"]);

    let migrated = false;
    const next = new URLSearchParams(searchParams);

    for (const [oldKey, filterType] of Object.entries(LEGACY_MAP)) {
      const v = next.get(oldKey);
      if (v != null) {
        next.delete(oldKey);
        const fVal = BOOL_YES.has(oldKey) ? (v === "true" ? "yes" : "no") : v;
        next.append("f", `${filterType}:${fVal}`);
        migrated = true;
      }
    }
    // Range params: combine min/max into single filter
    const rangeDone = new Set<string>();
    for (const [oldKey, filterType] of Object.entries(LEGACY_RANGE)) {
      if (rangeDone.has(filterType)) continue;
      const isMin = oldKey.includes("min");
      const minKey = isMin ? oldKey : oldKey.replace("max", "min");
      const maxKey = isMin ? oldKey.replace("min", "max") : oldKey;
      const lo = next.get(minKey);
      const hi = next.get(maxKey);
      if (lo != null || hi != null) {
        next.delete(minKey);
        next.delete(maxKey);
        let val: string;
        if (lo && hi && lo === hi) val = lo;
        else if (lo && hi) val = `${lo}-${hi}`;
        else if (lo) val = `${lo}+`;
        else val = `-${hi}`;
        next.append("f", `${filterType}:${val}`);
        rangeDone.add(filterType);
        migrated = true;
      }
    }
    // Date params
    const df = next.get("date_from");
    const dt = next.get("date_to");
    if (df || dt) {
      next.delete("date_from");
      next.delete("date_to");
      next.append("f", `date:${df ?? ""},${dt ?? ""}`);
      migrated = true;
    }
    // Near params
    const nLat = next.get("near_lat");
    const nLon = next.get("near_lon");
    const nRad = next.get("near_radius_km");
    if (nLat && nLon) {
      next.delete("near_lat");
      next.delete("near_lon");
      next.delete("near_radius_km");
      next.append("f", `near:${nLat},${nLon},${nRad ?? "1"}`);
      migrated = true;
    }

    if (migrated) {
      setSearchParamsRef.current(next, { replace: true });
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // --- Filter algebra: read filters from URL ---
  // Read raw values from searchParams — primitives are stable across renders
  const fParams = searchParams.getAll("f");
  const fKey = fParams.join("\0");  // stable string for memo dep
  const sortParam = searchParams.get("sort");
  const dirParam = searchParams.get("dir");
  const { filters: urlFilters, sort: browseSort, direction: browseDir } = useMemo(() => {
    const filters = fParams.map((raw) => {
      const colon = raw.indexOf(":");
      if (colon <= 0) return null;
      return { type: raw.slice(0, colon), value: raw.slice(colon + 1) };
    }).filter((f): f is { type: string; value: string } => f !== null);
    const sort = sortParam ?? "taken_at";
    const direction: "asc" | "desc" = dirParam === "asc" ? "asc" : "desc";
    return { filters, sort, direction };
  }, [fKey, sortParam, dirParam]); // eslint-disable-line react-hooks/exhaustive-deps

  // Add implicit library scope filter
  const filters: LeafFilter[] = useMemo(() => {
    const hasLib = urlFilters.some((f) => f.type === "library");
    if (hasLib || !libraryId) return urlFilters;
    return [...urlFilters, { type: "library", value: libraryId }];
  }, [urlFilters, libraryId]);

  // Photos, videos or both: names what the count is counting.
  const mediaFilter = urlFilters.find((f) => f.type === "media")?.value ?? null;

  // Legacy compat: read path from URL for directory tree
  const pathPrefix = searchParams.get("path") ?? undefined;

  // Add path filter if set via directory tree
  const filtersWithPath: LeafFilter[] = useMemo(() => {
    if (!pathPrefix) return filters;
    const hasPath = filters.some((f) => f.type === "path");
    if (hasPath) return filters;
    return [...filters, { type: "path", value: pathPrefix }];
  }, [filters, pathPrefix]);

  // Ref to avoid setSearchParams identity in useCallback deps
  const setSearchParamsRef = useRef(setSearchParams);
  setSearchParamsRef.current = setSearchParams;

  const handleSetFilter = useCallback(
    (type: string, value: string | null, how?: SearchWrite) => {
      setSearchParamsRef.current((prev) => {
        const next = new URLSearchParams(prev);
        const existing = next.getAll("f");
        next.delete("f");
        for (const raw of existing) {
          const colon = raw.indexOf(":");
          if (colon > 0 && raw.slice(0, colon) === type) continue;
          next.append("f", raw);
        }
        if (value != null && value !== "") {
          next.append("f", `${type}:${value}`);
        }
        return next;
      }, how);
    },
    [],
  );

  const handleSetSort = useCallback(
    (sort: string, dir: "asc" | "desc") => {
      setSearchParamsRef.current((prev) => {
        const next = new URLSearchParams(prev);
        if (sort && sort !== "taken_at") next.set("sort", sort);
        else next.delete("sort");
        if (dir && dir !== "desc") next.set("dir", dir);
        else next.delete("dir");
        return next;
      });
    },
    [],
  );

  const handleClearAll = useCallback(() => {
    setSearchParamsRef.current(new URLSearchParams());
  }, []);

  function setParam(key: string, value: string | null, how?: SearchWrite) {
    setSearchParamsRef.current((prev) => {
      const next = new URLSearchParams(prev);
      if (value) next.set(key, value);
      else next.delete(key);
      return next;
    }, how);
  }

  const apiKey = getApiKey();
  const isAuthenticated = Boolean(apiKey);

  const location = useLocation();
  const navigate = useNavigate();

  const {
    data: library,
    error: libraryError,
    isLoading: libraryLoading,
    isError: libraryIsError,
  } = useQuery({
    queryKey: ["library", libraryId],
    // A visitor's first request says where they came from (ADR-025).
    queryFn: () => getLibrary(libraryId!, isAuthenticated ? "" : cameFromQuery()),
    enabled: !!libraryId,
    retry: false,
  });

  const isPublicMode = !isAuthenticated && library?.is_public === true;
  const canFetchAssets = isAuthenticated || isPublicMode;

  useEffect(() => {
    if (
      libraryIsError &&
      !isAuthenticated &&
      libraryError instanceof ApiError &&
      libraryError.status === 401
    ) {
      const next = `${location.pathname}${location.search}`;
      navigate(`/login?next=${encodeURIComponent(next)}`, { replace: true });
    }
  }, [
    libraryIsError,
    isAuthenticated,
    libraryError,
    location.pathname,
    location.search,
    navigate,
  ]);

  // Poll the library's revision every 10 seconds: the server bumps it when
  // the library's clips change (another tab, another person, a scan). Then
  // refetch the grid, its facets and the folder counts (the folder tree's
  // top level and every folder open in it), at most every 30
  // seconds while it keeps changing, so a long ingest doesn't reload every
  // loaded page on every poll. Changes made here refresh themselves
  // (useClipActions invalidates everything).
  const queryClient = useQueryClient();
  const revisionQuery = useQuery({
    queryKey: ["library-revision", libraryId!],
    queryFn: () => getLibraryRevision(libraryId!),
    enabled: !!libraryId && canFetchAssets,
    refetchInterval: 10_000,
  });
  const revision = revisionQuery.data?.revision;
  useRevisionRefresh(
    `library:${libraryId}`,
    revision,
    () => {
      // Every cached grid and facet set, not just this one: a grid across
      // libraries holds this library's clips too. Only the ones on screen
      // refetch now; the rest refetch when next shown.
      void queryClient.invalidateQueries({ queryKey: ["unified-query"] });
      void queryClient.invalidateQueries({ queryKey: ["filtered-facets"] });
      void queryClient.invalidateQueries({ queryKey: ["directories", libraryId] });
    },
  );

  // Facets scoped to active filters
  const facetsQuery = useQuery({
    queryKey: ["filtered-facets", filtersWithPath],
    queryFn: () => getFilteredFacets(filtersWithPath),
    enabled: !!libraryId && canFetchAssets,
    staleTime: 5 * 60_000, // 5 minutes
  });
  const facets: FacetsResponse | null = facetsQuery.data ?? null;

  // The account lets searches ask its AI machine (Settings › AI): the search box's AI switch (a visitor's never, a
  // demo's included).
  const { data: tenantSettings } = useQuery({
    queryKey: ["tenant-settings"], queryFn: getTenantSettings, staleTime: 60_000, enabled: isAuthenticated,
  });

  // --- Unified query: one call for both browse and search ---
  const browseQuery = useInfiniteQuery({
    queryKey: ["unified-query", filtersWithPath, browseSort, browseDir],
    queryFn: ({ pageParam }) =>
      queryAssets(filtersWithPath, {
        sort: isPublicMode ? "taken_at" : browseSort, // a visitor's cursor can't carry names or EXIF
        dir: browseDir,
        after: pageParam,
        limit: PAGE_SIZE,
        // A search's best matches come apart with its first page, everything it found by date.
        best: filtersWithPath.some((f) => f.type === "query") ? BEST_FIRST : undefined,
      }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => lastPage?.next_cursor ?? undefined,
    enabled: !!libraryId && canFetchAssets,
  });

  const flatAssets: AssetPageItem[] = useMemo(() => {
    if (!browseQuery.data?.pages) return [];
    return browseQuery.data.pages.flatMap((p) =>
      (p?.items ?? []).map(pageItem),
    );
  }, [browseQuery.data]);

  // No more client-side sort — server handles it
  const displayAssets = flatAssets;

  const isLoading = browseQuery.isLoading;
  const isFetchingNextPage = browseQuery.isFetchingNextPage;
  const hasNextPage = browseQuery.hasNextPage ?? false;
  const fetchNextPage = browseQuery.fetchNextPage;
  const error = browseQuery.error;
  const isError = browseQuery.isError;

  // Stable ref for scroll/pagination handlers
  // A next page waits for a refresh in flight instead of cancelling it (the
  // default), which would keep the old pages and lose the refresh.
  const fetchNextPageRef = useRef(fetchNextPage);
  fetchNextPageRef.current = () => fetchNextPage({ cancelRefetch: false });

  const browseCount = useMemo(() => {
    return browseQuery.data?.pages.flatMap((p) => p?.items ?? []).length ?? 0;
  }, [browseQuery.data]);

  // To show "X of Y photos", look up the current directory node from its parent listing.
  // Only relevant when a pathPrefix is active (root has no single directory node).
  const dirParent = pathPrefix
    ? pathPrefix.includes("/")
      ? pathPrefix.slice(0, pathPrefix.lastIndexOf("/"))
      : undefined
    : undefined;
  const { data: parentDirNodes } = useQuery({
    queryKey: directoriesKey(libraryId!, dirParent ?? null),
    queryFn: () => listDirectories(libraryId!, dirParent),
    enabled: !!libraryId && !!pathPrefix && canFetchAssets,
  });
  const currentDirTotal = pathPrefix
    ? parentDirNodes?.find((d) => d.path === pathPrefix)?.asset_count
    : undefined;

  // Grouped by the date it's sorted by: a search's too, everything it found by the page's sort (its best matches
  // apart, above).
  const groups = useMemo(
    () => groupAssetsByDate(displayAssets, isPublicMode ? "taken_at" : browseSort),
    [displayAssets, isPublicMode, browseSort],
  );

  const orderedAssets = useMemo(
    () => groups.flatMap((g) => g.assets),
    [groups],
  );

  // A search's best matches, as Google Photos shows a search: the first page's, then, opened (More), by
  // relevance a page at a time, as many as there are (lib/bestMatches.ts).
  const firstBest = browseQuery.data?.pages[0]?.best ?? null;
  const searchKey = JSON.stringify(filtersWithPath);
  const [bestOpenFor, setBestOpenFor] = useState<string | null>(null);
  const bestOpen = bestOpenFor === searchKey;
  const bestQuery = useInfiniteQuery({
    queryKey: ["best-matches", filtersWithPath],
    queryFn: ({ pageParam }) => queryAssets(filtersWithPath, { after: pageParam, limit: BEST_MORE }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => lastPage?.next_cursor ?? undefined,
    enabled: bestOpen && !!firstBest,
  });
  const bestItems: AssetPageItem[] = useMemo(() => {
    if (!firstBest) return [];
    const opened = bestOpen ? bestQuery.data?.pages.flatMap((p) => p?.items ?? []) : undefined;
    const items = opened && opened.length >= firstBest.items.length ? opened : firstBest.items;
    return items.slice(0, firstBest.total).map(pageItem);
  }, [firstBest, bestOpen, bestQuery.data]);
  const { hasNextPage: moreBest, isFetchingNextPage: fetchingBest, fetchNextPage: fetchMoreBest } = bestQuery;
  const showMoreBest = useCallback(() => {
    if (!bestOpen) setBestOpenFor(searchKey);
    else if (moreBest && !fetchingBest) void fetchMoreBest();
  }, [bestOpen, searchKey, moreBest, fetchingBest, fetchMoreBest]);

  const orderedAssetIds = useMemo(
    () => orderedAssets.map((a) => a.asset_id),
    [orderedAssets],
  );
  const selection = useSelection(orderedAssetIds);
  const canEdit = useCanEdit(isAuthenticated);
  const canEditClips = useCanEditClips(libraryId, isAuthenticated);
  // Trying it as a viewer: nothing that changes anything (ratings, projects, saved searches) is offered.
  const demo = useIsDemo(isAuthenticated);
  const clipActions = useClipActions(selection.clear);

  // Auto-select new arrivals for dates the user has already selected.
  const prevAssetCountRef = useRef(0);
  useEffect(() => {
    if (orderedAssets.length <= prevAssetCountRef.current) {
      prevAssetCountRef.current = orderedAssets.length;
      return;
    }
    const newAssets = orderedAssets.slice(prevAssetCountRef.current);
    selection.autoSelectForDates(newAssets);
    prevAssetCountRef.current = orderedAssets.length;
  }, [orderedAssets, selection]);

  const [pickerAssetIds, setPickerAssetIds] = useState<string[] | null>(null);
  const [locationAssetIds, setLocationAssetIds] = useState<string[] | null>(null);
  const [showSaveAsProject, setShowSaveAsProject] = useState(false);

  // The open photo, in the address (lib/useOpenPhoto). It steps through the best matches when opened from them, else
  // through the days.
  const openPhoto = useOpenPhoto({
    address: [searchParams, setSearchParams],
    photos: lightboxFromBest ? bestItems : orderedAssets,
    hasMore: !lightboxFromBest && !!hasNextPage,
    gridEl,
    fromBest: lightboxFromBest,
    ready: canFetchAssets,
    isPublic: isPublicMode,
    publicLibraryId: libraryId,
    say: clipActions.say,
  });
  const { photos: lightboxAssets, open: openInViewer, step: stepInViewer, leave: leaveViewer } = openPhoto;

  // ---------------------------------------------------------------------------
  // Ratings
  // ---------------------------------------------------------------------------

  // Every clip whose rating can show: the days', the best matches (the days may not have reached them yet) and the
  // open one (a similar clip can be in neither).
  const openId = openPhoto.photo?.asset_id;
  const ratedIds = useMemo(
    () => [...orderedAssetIds, ...bestItems.map((a) => a.asset_id), ...(openId ? [openId] : [])],
    [orderedAssetIds, bestItems, openId],
  );
  // Ratings are a signed-in person's; a public page's visitor has none.
  const { ratingsMap, rate: handleRatingChange, rateSelection } = useRatings(
    ratedIds, !isPublicMode && !demo, clipActions.fail,
  );
  const handleBatchRating = useCallback(
    (update: RatingUpdate) => rateSelection(selection.toArray(), update),
    [selection, rateSelection],
  );

  // Clear selection on navigation (opening a photo isn't one)
  const searched = withoutPhoto(searchParams);
  useEffect(() => {
    selection.clear();
  }, [location.pathname, searched]); // eslint-disable-line react-hooks/exhaustive-deps

  const zoom = ZOOM_LEVELS[zoomLevel] ?? ZOOM_LEVELS[2];

  // The grid's groups and rows: a search's best matches first, then the days.
  const { gridGroups, virtualRows } = useMemo(() => {
    if (containerWidth <= 0) return { gridGroups: groups, virtualRows: [] as VirtualRowKind[] };
    let layout: GridLayout = { kind: "justified", rowHeight: zoom.justifiedHeight };
    if (containerWidth <= FIXED_GRID_BREAKPOINT) {
      const columns = Math.max(2, Math.floor(containerWidth / zoom.fixedCellWidth));
      const cellWidth = Math.floor(
        (containerWidth - ROW_GAP * (columns - 1)) / columns,
      );
      layout = { kind: "fixed", columns, rowHeight: Math.round(cellWidth * CELL_ASPECT_RATIO) };
    }
    const laid = searchRows(bestItems, firstBest?.total ?? 0, bestOpen, groups, containerWidth, layout, ROW_GAP);
    return { gridGroups: laid.groups, virtualRows: laid.rows };
  }, [groups, containerWidth, zoom, bestItems, firstBest, bestOpen]);

  // A new key function for every new set of rows: the virtualizer only
  // re-reads row heights when its count or key function changes, so a
  // refresh that keeps the row count would otherwise keep the old heights.
  const rowKey = useCallback((index: number) => index, [virtualRows]); // eslint-disable-line react-hooks/exhaustive-deps
  const rowVirtualizer = useVirtualizer({
    count: virtualRows.length,
    getScrollElement: () => parentEl,
    estimateSize: (index) =>
      virtualRows[index]?.height ?? zoom.justifiedHeight + ROW_GAP,
    getItemKey: rowKey,
    overscan: 3,
  });

  // A refresh that adds clips above a scrolled grid (newest first, during an
  // ingest) or takes some away keeps the first clip on screen where it was,
  // and a pill counts the clips it added above.
  const { newAbove, showNewAbove } = useScrollAnchor(
    parentEl,
    gridEl,
    virtualRows,
    gridGroups,
    JSON.stringify([filtersWithPath, browseSort, browseDir]),
  );

  useEffect(() => {
    if (!gridEl) return;
    const ro = new ResizeObserver((entries) => {
      setContainerWidth(entries[0]?.contentRect.width ?? 0);
    });
    ro.observe(gridEl);
    return () => ro.disconnect();
  }, [gridEl]);

  useLayoutEffect(() => {
    isFetchingNextPageRef.current = isFetchingNextPage;
  }, [isFetchingNextPage]);

  useLayoutEffect(() => {
    hasNextPageRef.current = hasNextPage;
  }, [hasNextPage]);

  useEffect(() => {
    if (!parentEl) return;
    const onScroll = () => {
      const { scrollTop, scrollHeight, clientHeight } = parentEl;
      if (
        scrollHeight - scrollTop - clientHeight < 400 &&
        hasNextPageRef.current &&
        !isFetchingNextPageRef.current
      ) {
        fetchNextPageRef.current();
      }
    };
    parentEl.addEventListener("scroll", onScroll);
    return () => parentEl.removeEventListener("scroll", onScroll);
  }, [parentEl]);

  const handleAssetClick = useCallback((asset: AssetPageItem, fromBest = false) => {
    setLightboxFromBest(fromBest);
    openInViewer(asset);
  }, [openInViewer]);

  const handleLightboxNavigate = useCallback(
    (index: number) => {
      const asset = lightboxAssets[index];
      if (asset) stepInViewer(asset);
      if (!lightboxFromBest && hasNextPage && !isFetchingNextPage && index >= lightboxAssets.length - 20) {
        fetchNextPageRef.current();
      }
    },
    [lightboxAssets, stepInViewer, lightboxFromBest, hasNextPage, isFetchingNextPage],
  );

  // A click in the viewer that narrows the page: out of the viewer, in the same change of the address.
  const narrowTo = (type: string, value: string | null | undefined) => {
    leaveViewer();
    handleSetFilter(type, value ?? null, LEAVING);
  };

  usePageTitle(library?.name);

  if (!libraryId) {
    return (
      <div className="text-gray-400">
        Invalid library.{" "}
        <Link to="/" className="text-indigo-400 hover:underline">
          Go to libraries
        </Link>
      </div>
    );
  }

  if (libraryLoading) {
    return (
      <div className="space-y-4">
        <div className="animate-pulse space-y-4">
          <div className="h-8 w-48 rounded-sm bg-gray-800" />
          <div className="flex gap-4">
            {Array.from({ length: 6 }).map((_, i) => (
              <div
                key={i}
                className="h-[220px] flex-1 rounded-lg bg-gray-800"
              />
            ))}
          </div>
        </div>
      </div>
    );
  }

  if (libraryIsError) {
    const isPrivateUnauth =
      !isAuthenticated &&
      libraryError instanceof ApiError &&
      libraryError.status === 401;
    if (isPrivateUnauth) return null;

    return (
      <div className="flex flex-col gap-4">
        <div className="flex items-center gap-2 text-sm text-gray-400">
          <Link to="/" className="hover:text-gray-300">
            Libraries
          </Link>
          <span>/</span>
          <span className="text-gray-300">{libraryId}</span>
        </div>
        <div className="rounded-lg border border-red-800/50 bg-red-900/20 px-4 py-3 text-red-400">
          <span>{(libraryError as ApiError).message}</span>
        </div>
      </div>
    );
  }

  // A search the server refused is said under the search box (FilterBar), where it's changed: not in place of the page.
  if (isError && error && !errorDismissed && !searchRefusal(error)) {
    return (
      <div className="flex flex-col gap-4">
        {library && (
          <div className="flex items-center gap-2 text-sm text-gray-400">
            <Link to="/" className="hover:text-gray-300">
              Libraries
            </Link>
            <span>/</span>
            <span className="text-gray-300">{library.name}</span>
          </div>
        )}
        <div className="flex items-center justify-between rounded-lg border border-red-800/50 bg-red-900/20 px-4 py-3 text-red-400">
          <span>{(error as Error).message}</span>
          <button
            type="button"
            onClick={() => setErrorDismissed(true)}
            className="rounded-sm px-2 py-1 text-sm font-medium hover:bg-red-900/30"
          >
            Dismiss
          </button>
        </div>
      </div>
    );
  }

  if (isError && errorDismissed && !searchRefusal(error)) {
    return (
      <div className="flex flex-col gap-4">
        <Link to="/" className="text-indigo-400 hover:underline">
          ← Back to libraries
        </Link>
      </div>
    );
  }


  return (
    <div className="flex flex-col gap-4 px-6 py-6">
      {isPublicMode && (
        <div className="flex items-center gap-2 text-xs text-gray-500">
          <span>🔒 Viewing as public guest</span>
          <span>·</span>
          <Link to="/login" className="text-indigo-400 hover:text-indigo-300">
            Sign in
          </Link>
        </div>
      )}
      {/* Breadcrumb + zoom control */}
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2 text-sm text-gray-400 min-w-0">
          <button
            type="button"
            className="md:hidden sideways:flex -ml-1 flex h-8 w-8 items-center justify-center rounded-lg text-gray-400 hover:bg-gray-800 hover:text-gray-100"
            onClick={() => setDrawerOpen(true)}
            aria-label="Open folder browser"
          >
            <svg className="h-5 w-5" viewBox="0 0 24 24" fill="none" aria-hidden>
              <path
                d="M3.75 6.75h16.5M3.75 12h16.5m-16.5 5.25h16.5"
                stroke="currentColor"
                strokeWidth="1.7"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>
          <Link to="/" className="hover:text-gray-300 shrink-0">
            Libraries
          </Link>
          <span>/</span>
          <span className="text-gray-300 truncate">{library?.name ?? ""}</span>
          {pathPrefix && (
            <>
              <span>/</span>
              <span className="text-gray-500 truncate">{pathPrefix}</span>
            </>
          )}
        </div>
        <ZoomControl value={zoomLevel} onChange={setZoomLevel} />
      </div>

      {/* Directory tree drawer — mobile only */}
      <DrawerOverlay open={drawerOpen} onClose={() => setDrawerOpen(false)}>
        <div className="p-3">
          <DirectoryTree
            libraryId={libraryId}
            activePath={pathPrefix ?? null}
            onNavigate={(path) => {
              setParam("path", path);
              setDrawerOpen(false);
            }}
            onExcludeFolder={
              canEditClips
                ? (path) => {
                    setDrawerOpen(false);
                    navigate(
                      `/libraries/${libraryId}/settings?tab=filters&exclude=${encodeURIComponent(path + "/**")}`,
                    );
                  }
                : undefined
            }
            onArchiveFolder={
              canEditClips
                ? (path, count) => {
                    setDrawerOpen(false);
                    clipActions.archiveFolder(libraryId, path, count);
                  }
                : undefined
            }
          />
        </div>
      </DrawerOverlay>

      {/* Filter bar */}
      <FilterBar
        filters={urlFilters}
        sort={browseSort}
        dir={browseDir}
        onSetFilter={handleSetFilter}
        onSetSort={handleSetSort}
        onClearAll={handleClearAll}
        facets={facets}
        onSaveAsProject={canEdit ? () => setShowSaveAsProject(true) : undefined}
        folder={pathPrefix}
        isPublic={isPublicMode}
        searchError={searchRefusal(error)}
        understood={browseQuery.data?.pages[0]?.understood ?? null}
        canAssist={!isPublicMode && !demo && tenantSettings?.assisted_search === true}
      />

      {showSaveAsProject && (
        <SaveSearchAsProjectModal
          savedQuery={buildSavedQuery(filtersWithPath, browseSort, browseDir)}
          onClose={() => setShowSaveAsProject(false)}
        />
      )}

      {/* Toolbar: status line */}
      {!isLoading && browseCount > 0 && (
        <p className="text-xs text-gray-500">
          {mediaCount(browseCount, mediaFilter, currentDirTotal)}
        </p>
      )}

      {isLoading ? (
        <div className="flex gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <div
              key={i}
              className="h-[220px] flex-1 animate-pulse rounded-lg bg-gray-800"
            />
          ))}
        </div>
      ) : displayAssets.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-lg border border-gray-700/50 bg-gray-900/50 py-16 text-center px-6">
          {urlFilters.length > 0 ? (
            // Browse mode with active filters — no matches
            <>
              <svg
                className="mb-3 h-10 w-10 text-gray-600"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                aria-hidden
              >
                <line x1="4" y1="6" x2="20" y2="6" />
                <line x1="7" y1="12" x2="17" y2="12" />
                <line x1="10" y1="18" x2="14" y2="18" />
              </svg>
              <p className="text-sm text-gray-400 mb-2">Nothing matches your filters</p>
              <button
                type="button"
                onClick={handleClearAll}
                className="mt-2 rounded-md bg-gray-700 px-3 py-1.5 text-xs text-gray-200 hover:bg-gray-600"
              >
                Clear all filters
              </button>
            </>
          ) : pathPrefix ? (
            // Browse mode, path filter active, empty folder
            <p className="text-sm text-gray-400">Nothing in this folder</p>
          ) : (
            <>
              <svg
                className="mb-3 h-10 w-10 text-gray-600"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                aria-hidden
              >
                <rect x="3" y="5" width="18" height="14" rx="2" />
                <circle cx="8.5" cy="10.5" r="1.5" />
                <path d="M21 15l-5-5L5 19" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <p className="text-sm text-gray-400">Nothing here yet</p>
              <p className="mt-1 text-xs text-gray-600">
                Photos and videos appear once the library is scanned.
              </p>
            </>
          )}
        </div>
      ) : (
        <div ref={setGridEl} tabIndex={-1} className="outline-hidden" style={{ width: "100%" }}>
          <NewClipsPill count={newAbove} onClick={showNewAbove} />
          <div
            style={{
              height: `${rowVirtualizer.getTotalSize()}px`,
              width: "100%",
              position: "relative",
            }}
          >
            {rowVirtualizer.getVirtualItems().map((virtualItem) => {
              const vr = virtualRows[virtualItem.index];
              if (!vr) return null;

              const commonStyle: React.CSSProperties = {
                position: "absolute",
                top: 0,
                left: 0,
                width: "100%",
                height: `${virtualItem.size}px`,
                transform: `translateY(${virtualItem.start}px)`,
              };

              if (vr.type === "header") {
                const headerGroup = gridGroups[vr.groupIndex];
                const groupIds = headerGroup?.assets.map((a) => a.asset_id) ?? [];
                const allSelected = groupIds.length > 0 && groupIds.every((id) => selection.has(id));
                return (
                  <div
                    key={virtualItem.key}
                    style={commonStyle}
                    className="flex items-end"
                  >
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => selection.selectGroup(groupIds, headerGroup?.dateIso)}
                        className="flex items-center gap-2 px-1 py-2 text-sm font-semibold text-gray-400 hover:text-gray-200"
                      >
                        <span className={`inline-flex h-4 w-4 items-center justify-center rounded border transition-all ${
                          allSelected
                            ? "border-indigo-500 bg-indigo-600"
                            : "border-gray-600 opacity-0 group-hover:opacity-100"
                        } ${selection.isActive ? "opacity-100" : ""}`}>
                          {allSelected && (
                            <svg className="h-2.5 w-2.5 text-white" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                              <polyline points="20 6 9 17 4 12" />
                            </svg>
                          )}
                        </span>
                        {vr.label}
                      </button>
                      <span className="rounded-full bg-gray-700 px-2 py-0.5 text-xs text-gray-400">
                        {vr.count ?? headerGroup?.assets.length ?? 0}
                      </span>
                      {vr.dateIso && (
                        <button
                          type="button"
                          title="Browse all photos from this date"
                          onClick={() => {
                            setSearchParams((prev) => {
                              const next = new URLSearchParams(prev);
                              next.set("date_from", vr.dateIso!);
                              next.set("date_to", vr.dateIso!);
                              next.delete("q");
                              return next;
                            });
                          }}
                          className="p-1 text-gray-500 hover:text-indigo-400 transition-colors"
                        >
                          <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                            <path d="M5 12h14M12 5l7 7-7 7" />
                          </svg>
                        </button>
                      )}
                    </div>
                  </div>
                );
              }

              if (vr.type === "more") {
                return (
                  <div key={virtualItem.key} style={commonStyle} className="flex items-center justify-center">
                    <button
                      type="button"
                      onClick={showMoreBest}
                      disabled={fetchingBest}
                      className="rounded-full border border-gray-600 px-6 py-1.5 text-sm font-medium text-indigo-300 hover:bg-gray-800 disabled:opacity-50"
                    >
                      More
                    </button>
                  </div>
                );
              }

              const group = gridGroups[vr.groupIndex];
              if (!group) return null;
              const { justifiedRow } = vr;
              // A search's best matches: opened from them, the lightbox steps through them.
              const fromBest = gridGroups !== groups && vr.groupIndex === 0;

              let x = 0;

              return (
                <div key={virtualItem.key} style={commonStyle}>
                  <div
                    className="relative"
                    style={{
                      height: `${justifiedRow.height}px`,
                      marginTop: `${ROW_GAP}px`,
                    }}
                  >
                    {justifiedRow.items.map((itemIndex, idx) => {
                      const asset = group.assets[itemIndex];
                      if (!asset) return null;
                      const width = justifiedRow.widths[idx];
                      const left = x;
                      x += width + ROW_GAP;

                      const aspectRatio =
                        justifiedRow.widths[idx] / justifiedRow.height;
                      // A phone's best matches: the last tile says how many more, and shows them.
                      const more = vr.more && idx === justifiedRow.items.length - 1 ? vr.more : null;

                      return (
                        <div
                          key={asset.asset_id}
                          className="absolute"
                          style={{
                            left,
                            top: 0,
                            width,
                            height: "100%",
                          }}
                        >
                          <AssetCell
                            asset={asset}
                            onClick={() => (more ? showMoreBest() : handleAssetClick(asset, fromBest))}
                            aspectRatio={aspectRatio}
                            isPublic={isPublicMode}
                            publicLibraryId={libraryId}
                            selected={selection.has(asset.asset_id)}
                            selectionActive={selection.isActive}
                            onSelect={(e) => selection.toggle(asset.asset_id, { shiftKey: e.shiftKey })}
                            rating={ratingsMap[asset.asset_id]}
                            onFavoriteToggle={demo || !ratingsMap[asset.asset_id] ? undefined : (id) => handleRatingChange(id, { favorite: !ratingsMap[id]?.favorite })}
                          />
                          {more && (
                            <div className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-lg bg-black/60 text-2xl font-semibold text-white">
                              +{more}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>

          {isFetchingNextPage && (
            <div className="flex justify-center py-4">
              <div
                className="h-8 w-8 animate-spin rounded-full border-2 border-gray-600 border-t-indigo-500"
                aria-hidden
              />
            </div>
          )}
        </div>
      )}

      {openPhoto.photo && (
        <Lightbox
          asset={openPhoto.photo}
          assets={lightboxAssets}
          hasMore={openPhoto.hasMore}
          onClose={openPhoto.close}
          onNavigate={handleLightboxNavigate}
          onTagClick={(tag) => narrowTo("tag", tag)}
          onPathClick={(path) => {
            leaveViewer();
            setParam("path", path, LEAVING);
          }}
          onDateClick={(day) => narrowTo("date", composeDate(day, day))}
          onAddToProject={canEdit && !demo ? (assetId) => setPickerAssetIds([assetId]) : undefined}
          onArchive={canEditClips ? (assetId) => {
            leaveViewer();
            void clipActions.archive([assetId]);
          } : undefined}
          onTrash={canEditClips ? (assetId) => {
            leaveViewer();
            clipActions.trash([assetId]);
          } : undefined}
          rating={ratingsMap[openPhoto.photo.asset_id]}
          onRatingChange={demo || !ratingsMap[openPhoto.photo.asset_id] ? undefined : handleRatingChange}
          libraryId={libraryId}
          isPublic={isPublicMode}
          publicLibraryId={libraryId}
          onSimilarClick={(similarAsset, startAt) => {
            setSimilarStart(startAt != null ? { assetId: similarAsset.asset_id, startAt } : null);
            stepInViewer(similarAsset);
          }}
          startAt={similarStart?.assetId === openPhoto.photo.asset_id ? similarStart.startAt : undefined}
          onFilterClick={(params) => {
            leaveViewer();
            if (params.camera_make) narrowTo("camera_make", params.camera_make);
            if (params.camera_model) narrowTo("camera_model", params.camera_model);
            if (params.lens_model) narrowTo("lens", params.lens_model);
            if (params.iso_min || params.iso_max) {
              const v = params.iso_min === params.iso_max ? params.iso_min : `${params.iso_min ?? ""}-${params.iso_max ?? ""}`;
              narrowTo("iso", v);
            }
            if (params.aperture_min || params.aperture_max) {
              const v = params.aperture_min === params.aperture_max ? params.aperture_min : `${params.aperture_min ?? ""}-${params.aperture_max ?? ""}`;
              narrowTo("aperture", v);
            }
            if (params.exposure_min_us || params.exposure_max_us) {
              const v = params.exposure_min_us === params.exposure_max_us ? params.exposure_min_us : `${params.exposure_min_us ?? ""}-${params.exposure_max_us ?? ""}`;
              narrowTo("exposure", v);
            }
            if (params.has_exposure) narrowTo("has_exposure", params.has_exposure === "true" ? "yes" : "no");
            if (params.has_gps) narrowTo("has_gps", params.has_gps === "true" ? "yes" : "no");
            if (params.media_type) narrowTo("media", params.media_type);
          }}
          onNearbyClick={(lat, lon) => narrowTo("near", composeNear(String(lat), String(lon), "1"))}
        />
      )}

      {/* Selection toolbar */}
      <SelectionToolbar count={selection.count} onClear={selection.clear}>
        {!demo && (
          <>
            <HeartButton
              favorite={false}
              onClick={() => handleBatchRating({ favorite: true })}
              size="sm"
            />
            <StarPicker
              stars={0}
              onChange={(stars) => handleBatchRating({ stars })}
              size="sm"
            />
            <ColorPicker
              color={null}
              onChange={(color) => handleBatchRating({ color })}
              size="sm"
            />
          </>
        )}
        {(canEdit || canEditClips) && <div className="h-4 w-px bg-gray-700" />}
        {/* Projects are the account's editors' (the API's require_editor, naming no library): a viewer rates. */}
        {canEdit && (
          <button
            type="button"
            onClick={() => setPickerAssetIds(selection.toArray())}
            className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
          >
            Add to project
          </button>
        )}
        {/* Location, archive and trash are this library's editors'. */}
        {canEditClips && (
          <>
            <button
              type="button"
              onClick={() => setLocationAssetIds(selection.toArray())}
              className="rounded-lg border border-gray-600 px-3 py-1.5 text-sm font-medium text-gray-200 transition-colors hover:bg-gray-800"
            >
              Set location…
            </button>
            <button
              type="button"
              disabled={clipActions.busy}
              onClick={() => void clipActions.archive(selection.toArray())}
              title="Out of sight, kept forever with everything they have"
              className="rounded-lg border border-gray-600 px-3 py-1.5 text-sm font-medium text-gray-200 transition-colors hover:bg-gray-800 disabled:opacity-50"
            >
              Archive
            </button>
            <button
              type="button"
              disabled={clipActions.busy}
              onClick={() => clipActions.trash(selection.toArray())}
              className="rounded-lg border border-red-900/60 px-3 py-1.5 text-sm font-medium text-red-300 transition-colors hover:bg-red-950/50 disabled:opacity-50"
            >
              Move to trash
            </button>
          </>
        )}
      </SelectionToolbar>

      {locationAssetIds && (
        <SetLocationModal
          assetIds={locationAssetIds}
          nameOf={(id) => {
            const a = orderedAssets.find((x) => x.asset_id === id);
            return a ? a.rel_path.split("/").pop() || id : id;
          }}
          onClose={() => setLocationAssetIds(null)}
        />
      )}

      {/* Project picker */}
      {pickerAssetIds && (
        <ProjectPicker
          assetIds={pickerAssetIds}
          onClose={() => setPickerAssetIds(null)}
          onDone={selection.clear}
        />
      )}
      {clipActions.ui}
    </div>
  );
}
