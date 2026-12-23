import { useMemo, useRef, useEffect, useState, useCallback, useLayoutEffect } from "react";
import { useLocation } from "react-router-dom";
import { useSearchParamsBatched } from "../lib/useSearchParamsBatched";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  createSavedView,
  getFilteredFacets,
  getTenantSettings,
  listLibraries,
  queryAssets,
  searchRefusal,
} from "../api/client";
import type { QueryItem } from "../api/client";
import { AssetCell } from "../components/AssetCell";
import { ProjectPicker } from "../components/ProjectPicker";
import { SetLocationModal } from "../components/SetLocationModal";
import { useCanEdit, useCanEditClips, useIsDemo } from "../lib/useCanEdit";
import { useClipActions } from "../lib/useClipActions";
import { useRatings, type RatingUpdate } from "../lib/useRatings";
import { useRevisionRefresh } from "../lib/useRevisionRefresh";
import { Lightbox } from "../components/Lightbox";
import { FilterBar } from "../components/FilterBar";
import { SelectionToolbar } from "../components/SelectionToolbar";
import { SaveSearchAsProjectModal } from "../components/SaveSearchAsProjectModal";
import { ZoomControl } from "../components/ZoomControl";
import type { AssetPageItem, BrowseItem } from "../api/types";
import { HeartButton, StarPicker, ColorPicker } from "../components/RatingControls";
import { useScrollContainer } from "../context/ScrollContainerContext";
import { groupAssetsByDate } from "../lib/groupByDate";
import { useSelection } from "../lib/useSelection";
import { BEST_FIRST, BEST_MORE, searchRows, type GridLayout } from "../lib/bestMatches";
import { useScrollAnchor } from "../lib/useScrollAnchor";
import { NewClipsPill } from "../components/NewClipsPill";
import { useLocalStorage } from "../lib/useLocalStorage";
import type { VirtualRowKind } from "../lib/virtualRows";
import { buildSavedQuery, composeDate, composeNear } from "../lib/queryFilter";

const PAGE_SIZE = 100;
const ROW_GAP = 4;
const FIXED_GRID_BREAKPOINT = 700;

const ZOOM_LEVELS = [
  { justifiedHeight: 120, fixedCellWidth: 100 },
  { justifiedHeight: 170, fixedCellWidth: 130 },
  { justifiedHeight: 220, fixedCellWidth: 150 },
  { justifiedHeight: 300, fixedCellWidth: 200 },
  { justifiedHeight: 420, fixedCellWidth: 280 },
] as const;

const CELL_ASPECT_RATIO = 1.0;

/** A query's clip as the grid and lightbox take it, with its library. */
function browseItem(item: QueryItem): BrowseItem {
  return {
    asset_id: item.asset_id,
    library_id: item.library_id,
    library_name: item.library_name,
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
    created_at: item.created_at,
    changed_at: item.changed_at ?? null,
    search_context: item.search_context,
  };
}

export default function UnifiedBrowsePage() {
  const [searchParams, setSearchParams] = useSearchParamsBatched();
  const location = useLocation();
  const queryClient = useQueryClient();
  const parentEl = useScrollContainer();
  const isFetchingNextPageRef = useRef(false);
  const hasNextPageRef = useRef(false);
  const [containerWidth, setContainerWidth] = useState(0);
  // The grid's own box, not the scroll container: the page pads the grid,
  // so the scroll container is wider than the rows can be. State, not a
  // ref, because the grid mounts only once there are assets.
  const [gridEl, setGridEl] = useState<HTMLDivElement | null>(null);
  const [lightboxAsset, setLightboxAsset] = useState<AssetPageItem | null>(null);
  // Opened from a search's best matches: the lightbox steps through them, else through the days.
  const [lightboxFromBest, setLightboxFromBest] = useState(false);
  const [zoomLevel, setZoomLevel] = useLocalStorage("lv_grid_zoom", 2);
  const [showSaveModal, setShowSaveModal] = useState(false);
  const [saveViewName, setSaveViewName] = useState("");
  const [savingView, setSavingView] = useState(false);

  // --- Migrate legacy URL params to f= format on mount ---
  useEffect(() => {
    const LEGACY_MAP: Record<string, string> = {
      q: "query", tag: "tag", media_type: "media",
      camera_make: "camera_make", camera_model: "camera_model",
      lens_model: "lens", color: "color", favorite: "favorite",
      has_gps: "has_gps", has_faces: "has_faces", has_exposure: "has_exposure",
      has_rating: "has_rating", has_color: "has_color", person_id: "person",
      library_id: "library",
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
    const df = next.get("date_from");
    const dt = next.get("date_to");
    if (df || dt) {
      next.delete("date_from");
      next.delete("date_to");
      next.append("f", `date:${df ?? ""},${dt ?? ""}`);
      migrated = true;
    }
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
  // Read raw values — primitives are stable across renders
  const fParams = searchParams.getAll("f");
  const fKey = fParams.join("\0");
  const sortParam = searchParams.get("sort");
  const dirParam = searchParams.get("dir");
  const { filters, sort: browseSort, direction: browseDir } = useMemo(() => {
    const parsed = fParams.map((raw) => {
      const colon = raw.indexOf(":");
      if (colon <= 0) return null;
      return { type: raw.slice(0, colon), value: raw.slice(colon + 1) };
    }).filter((f): f is { type: string; value: string } => f !== null);
    const sort = sortParam ?? "taken_at";
    const direction: "asc" | "desc" = dirParam === "asc" ? "asc" : "desc";
    return { filters: parsed, sort, direction };
  }, [fKey, sortParam, dirParam]); // eslint-disable-line react-hooks/exhaustive-deps

  // Ref to avoid setSearchParams identity in useCallback deps
  const setSearchParamsRef = useRef(setSearchParams);
  setSearchParamsRef.current = setSearchParams;

  const handleSetFilter = useCallback(
    (type: string, value: string | null) => {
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
      });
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

  const browseFavorite = filters.some((f) => f.type === "favorite" && f.value === "yes");

  // --- Unified query: one call for both browse and search ---
  // The account lets searches ask its AI machine (Settings › AI): the search box's AI switch.
  const { data: tenantSettings } = useQuery({ queryKey: ["tenant-settings"], queryFn: getTenantSettings, staleTime: 60_000 });
  const browseQuery = useInfiniteQuery({
    queryKey: ["unified-query", filters, browseSort, browseDir],
    queryFn: ({ pageParam }) =>
      queryAssets(filters, {
        sort: browseSort,
        dir: browseDir,
        after: pageParam,
        limit: PAGE_SIZE,
        // A search's best matches come apart with its first page, everything it found by date.
        best: filters.some((f) => f.type === "query") ? BEST_FIRST : undefined,
      }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => lastPage?.next_cursor ?? undefined,
  });

  // --- Facets scoped to active filters ---
  const facetsQuery = useQuery({
    queryKey: ["filtered-facets", filters],
    queryFn: () => getFilteredFacets(filters),
    staleTime: 30_000,
  });

  // Follow every library's revision, from the library list (the sidebar's
  // query): when one changes elsewhere (another tab, another person, a
  // scan), or a library comes or goes, refetch the grid and its facets, at
  // most every 30 seconds while they keep changing. Changes made here
  // refresh themselves (useClipActions invalidates everything). Sorted:
  // the server doesn't promise an order.
  const { data: libraries } = useQuery({
    queryKey: ["libraries", false],
    queryFn: () => listLibraries(false),
    refetchInterval: 10_000,
  });
  const revisions = libraries
    ?.map((l) => `${l.library_id}:${l.revision ?? 0}`)
    .sort()
    .join(",");
  useRevisionRefresh("all-libraries", revisions, () => {
    void queryClient.invalidateQueries({ queryKey: ["unified-query"] });
    void queryClient.invalidateQueries({ queryKey: ["filtered-facets"] });
  });

  const flatAssets: BrowseItem[] = useMemo(() => {
    if (!browseQuery.data?.pages) return [];
    return browseQuery.data.pages.flatMap((p) =>
      (p?.items ?? []).map(browseItem),
    );
  }, [browseQuery.data]);

  // Build a library name lookup from the browse results
  const libraryNames: Record<string, string> = useMemo(() => {
    const map: Record<string, string> = {};
    for (const a of flatAssets) {
      if (a.library_id && a.library_name) {
        map[a.library_id] = a.library_name;
      }
    }
    return map;
  }, [flatAssets]);

  const isLoading = browseQuery.isLoading;
  const isFetchingNextPage = browseQuery.isFetchingNextPage;
  const hasNextPage = browseQuery.hasNextPage;
  const fetchNextPage = browseQuery.fetchNextPage;

  // Stable ref for scroll handler — avoids re-attaching listener on every data update
  // A next page waits for a refresh in flight instead of cancelling it (the
  // default), which would keep the old pages and lose the refresh.
  const fetchNextPageRef = useRef(fetchNextPage);
  fetchNextPageRef.current = () => fetchNextPage({ cancelRefetch: false });

  const browseCount = flatAssets.length;

  // Grouped by the date it's sorted by: a search's too, everything it found by the page's sort (its best matches
  // apart, above).
  const groups = useMemo(
    () => groupAssetsByDate(flatAssets, browseSort),
    [flatAssets, browseSort],
  );

  const orderedAssets = useMemo(
    () => groups.flatMap((g) => g.assets),
    [groups],
  );

  // A search's best matches, as Google Photos shows a search: the first page's, then, opened (More), by
  // relevance a page at a time, as many as there are (lib/bestMatches.ts).
  const firstBest = browseQuery.data?.pages[0]?.best ?? null;
  const searchKey = JSON.stringify(filters);
  const [bestOpenFor, setBestOpenFor] = useState<string | null>(null);
  const bestOpen = bestOpenFor === searchKey;
  const bestQuery = useInfiniteQuery({
    queryKey: ["best-matches", filters],
    queryFn: ({ pageParam }) => queryAssets(filters, { after: pageParam, limit: BEST_MORE }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => lastPage?.next_cursor ?? undefined,
    enabled: bestOpen && !!firstBest,
  });
  const bestItems: BrowseItem[] = useMemo(() => {
    if (!firstBest) return [];
    const opened = bestOpen ? bestQuery.data?.pages.flatMap((p) => p?.items ?? []) : undefined;
    const items = opened && opened.length >= firstBest.items.length ? opened : firstBest.items;
    return items.slice(0, firstBest.total).map(browseItem);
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
  const canEdit = useCanEdit();
  // Clips go by their library's role, which can differ from the account's: any library here, each clip's in the viewer.
  const canEditClips = useCanEditClips();
  // Trying it as a viewer: nothing that changes anything (ratings, projects, saved searches) is offered.
  const demo = useIsDemo();
  const clipActions = useClipActions(selection.clear);
  const [pickerAssetIds, setPickerAssetIds] = useState<string[] | null>(null);
  const [locationAssetIds, setLocationAssetIds] = useState<string[] | null>(null);
  const [showSaveAsProject, setShowSaveAsProject] = useState(false);

  // ---------------------------------------------------------------------------
  // Ratings
  // ---------------------------------------------------------------------------

  // Every clip whose rating can show: the days', the best matches (the days may not have reached them yet) and the
  // open one (a refresh can leave it out of both).
  const openId = lightboxAsset?.asset_id;
  const ratedIds = useMemo(
    () => [...orderedAssetIds, ...bestItems.map((a) => a.asset_id), ...(openId ? [openId] : [])],
    [orderedAssetIds, bestItems, openId],
  );
  const { ratingsMap, rate: handleRatingChange, rateSelection } = useRatings(ratedIds, !demo, clipActions.fail);
  const handleBatchRating = useCallback(
    (update: RatingUpdate) => rateSelection(selection.toArray(), update),
    [selection, rateSelection],
  );

  // Clear selection on navigation
  useEffect(() => {
    selection.clear();
  }, [location.pathname, location.search]); // eslint-disable-line react-hooks/exhaustive-deps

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
    JSON.stringify([filters, browseSort, browseDir]),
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
    setLightboxAsset(asset);
  }, []);

  const handleLightboxClose = useCallback(() => {
    setLightboxAsset(null);
  }, []);

  // The lightbox steps through the best matches when opened from them, else through the days.
  const lightboxAssets = lightboxFromBest ? bestItems : orderedAssets;
  const handleLightboxNavigate = useCallback(
    (index: number) => {
      const asset = lightboxAssets[index];
      if (asset) setLightboxAsset(asset);
      if (!lightboxFromBest && hasNextPage && !isFetchingNextPage && index >= lightboxAssets.length - 20) {
        fetchNextPageRef.current();
      }
    },
    [lightboxAssets, lightboxFromBest, hasNextPage, isFetchingNextPage],
  );

  const handleLightboxDateClick = useCallback(
    (dateStr: string) => {
      handleSetFilter("date", composeDate(dateStr, dateStr));
      setLightboxAsset(null);
    },
    [handleSetFilter],
  );

  // Determine page title based on active filters
  const pageTitle = useMemo(() => {
    if (browseFavorite) return "Favorites";
    return "All Photos";
  }, [browseFavorite]);

  const hasActiveFilters = filters.length > 0;

  const handleSaveView = useCallback(async () => {
    if (!saveViewName.trim()) return;
    setSavingView(true);
    try {
      await createSavedView(saveViewName.trim(), searchParams.toString());
      queryClient.invalidateQueries({ queryKey: ["saved-views"] });
      setShowSaveModal(false);
      setSaveViewName("");
    } finally {
      setSavingView(false);
    }
  }, [saveViewName, searchParams, queryClient]);

  return (
    <div className="flex flex-col gap-4 px-6 py-6">
      {/* Breadcrumb + zoom control */}
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2 text-sm text-gray-400 min-w-0">
          <span className="text-gray-300 truncate">{pageTitle}</span>
        </div>
        <div className="flex items-center gap-2">
          {hasActiveFilters && !demo && (
            <button
              type="button"
              onClick={() => {
                setSaveViewName("");
                setShowSaveModal(true);
              }}
              className="rounded-md bg-gray-700 px-2.5 py-1 text-xs font-medium text-gray-200 hover:bg-gray-600"
            >
              Save search
            </button>
          )}
          <ZoomControl value={zoomLevel} onChange={setZoomLevel} />
        </div>
      </div>

      {/* Save search modal (a saved search: GET /v1/views) */}
      {showSaveModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60" onClick={() => setShowSaveModal(false)}>
          <div className="w-80 rounded-lg border border-gray-700 bg-gray-900 p-4 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <h3 className="mb-3 text-sm font-semibold text-gray-200">Save this search</h3>
            <input
              type="text"
              value={saveViewName}
              onChange={(e) => setSaveViewName(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") handleSaveView(); }}
              placeholder="Search name"
              autoFocus
              className="mb-3 w-full rounded-md border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 placeholder-gray-500 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowSaveModal(false)}
                className="rounded-md px-3 py-1.5 text-xs text-gray-400 hover:text-gray-200"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleSaveView}
                disabled={!saveViewName.trim() || savingView}
                className="rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {savingView ? "Saving..." : "Save"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Filter bar */}
      <FilterBar
        filters={filters}
        sort={browseSort}
        dir={browseDir}
        onSetFilter={handleSetFilter}
        onSetSort={handleSetSort}
        onClearAll={handleClearAll}
        facets={facetsQuery.data ?? null}
        onSaveAsProject={canEdit ? () => setShowSaveAsProject(true) : undefined}
        searchError={searchRefusal(browseQuery.error)}
        understood={browseQuery.data?.pages[0]?.understood ?? null}
        canAssist={!demo && tenantSettings?.assisted_search === true}
      />

      {showSaveAsProject && (
        <SaveSearchAsProjectModal
          savedQuery={buildSavedQuery(filters, browseSort, browseDir)}
          onClose={() => setShowSaveAsProject(false)}
        />
      )}

      {/* Status line */}
      {!isLoading && browseCount > 0 && (
        <p className="text-xs text-gray-500">
          {browseCount.toLocaleString()} photo{browseCount === 1 ? "" : "s"}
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
      ) : flatAssets.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-lg border border-gray-700/50 bg-gray-900/50 py-16 text-center px-6">
          {browseFavorite ? (
            <>
              <svg className="mb-3 h-10 w-10 text-gray-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden>
                <path strokeLinecap="round" strokeLinejoin="round" d="M20.84 4.61a5.5 5.5 0 00-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 00-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 000-7.78z" />
              </svg>
              <p className="text-sm text-gray-400">No favorites yet</p>
              <p className="mt-1 text-xs text-gray-600">Heart an image to add it here.</p>
            </>
          ) : filters.length > 0 ? (
            <>
              <svg className="mb-3 h-10 w-10 text-gray-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden>
                <line x1="4" y1="6" x2="20" y2="6" />
                <line x1="7" y1="12" x2="17" y2="12" />
                <line x1="10" y1="18" x2="14" y2="18" />
              </svg>
              <p className="text-sm text-gray-400 mb-2">No photos match your filters</p>
              <button
                type="button"
                onClick={() => {
                  setSearchParams(new URLSearchParams());
                }}
                className="mt-2 rounded-md bg-gray-700 px-3 py-1.5 text-xs text-gray-200 hover:bg-gray-600"
              >
                Clear all filters
              </button>
            </>
          ) : (
            <>
              <svg className="mb-3 h-10 w-10 text-gray-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden>
                <rect x="3" y="5" width="18" height="14" rx="2" />
                <circle cx="8.5" cy="10.5" r="1.5" />
                <path d="M21 15l-5-5L5 19" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <p className="text-sm text-gray-400">No photos yet</p>
              <p className="mt-1 text-xs text-gray-600">Add a library and ingest some photos to get started.</p>
            </>
          )}
        </div>
      ) : (
        <div ref={setGridEl} style={{ width: "100%" }}>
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
                            handleSetFilter("date", composeDate(vr.dateIso!, vr.dateIso!));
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
                      const asset = group.assets[itemIndex] as BrowseItem | undefined;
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
                            selected={selection.has(asset.asset_id)}
                            selectionActive={selection.isActive}
                            onSelect={(e) => selection.toggle(asset.asset_id, { shiftKey: e.shiftKey })}
                            rating={ratingsMap[asset.asset_id]}
                            onFavoriteToggle={demo || !ratingsMap[asset.asset_id] ? undefined : (id) => handleRatingChange(id, { favorite: !ratingsMap[id]?.favorite })}
                            libraryName={libraryNames[asset.library_id]}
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

      {lightboxAsset && (
        <Lightbox
          asset={lightboxAsset}
          assets={lightboxAssets}
          hasMore={lightboxFromBest ? false : hasNextPage}
          onClose={handleLightboxClose}
          onNavigate={handleLightboxNavigate}
          onDateClick={handleLightboxDateClick}
          onAddToProject={canEdit && !demo ? (assetId) => setPickerAssetIds([assetId]) : undefined}
          onArchive={canEditClips ? (assetId) => {
            setLightboxAsset(null);
            void clipActions.archive([assetId]);
          } : undefined}
          onTrash={canEditClips ? (assetId) => {
            setLightboxAsset(null);
            clipActions.trash([assetId]);
          } : undefined}
          rating={lightboxAsset ? ratingsMap[lightboxAsset.asset_id] : undefined}
          onRatingChange={demo || !ratingsMap[lightboxAsset.asset_id] ? undefined : handleRatingChange}
          onTagClick={(tag) => {
            setLightboxAsset(null);
            handleSetFilter("tag", tag);
          }}
          onFilterClick={(params) => {
            setLightboxAsset(null);
            // Translate old-style lightbox params to filter algebra types
            if (params.camera_make) handleSetFilter("camera_make", params.camera_make);
            if (params.camera_model) handleSetFilter("camera_model", params.camera_model);
            if (params.lens_model) handleSetFilter("lens", params.lens_model);
            if (params.iso_min || params.iso_max) {
              const v = params.iso_min === params.iso_max ? params.iso_min : `${params.iso_min ?? ""}-${params.iso_max ?? ""}`;
              handleSetFilter("iso", v);
            }
            if (params.aperture_min || params.aperture_max) {
              const v = params.aperture_min === params.aperture_max ? params.aperture_min : `${params.aperture_min ?? ""}-${params.aperture_max ?? ""}`;
              handleSetFilter("aperture", v);
            }
            if (params.exposure_min_us || params.exposure_max_us) {
              const v = params.exposure_min_us === params.exposure_max_us ? params.exposure_min_us : `${params.exposure_min_us ?? ""}-${params.exposure_max_us ?? ""}`;
              handleSetFilter("exposure", v);
            }
            if (params.focal_length_min || params.focal_length_max) {
              const v = params.focal_length_min === params.focal_length_max ? params.focal_length_min : `${params.focal_length_min ?? ""}-${params.focal_length_max ?? ""}`;
              handleSetFilter("focal_length", v);
            }
            if (params.has_exposure) handleSetFilter("has_exposure", params.has_exposure === "true" ? "yes" : "no");
            if (params.has_gps) handleSetFilter("has_gps", params.has_gps === "true" ? "yes" : "no");
            if (params.media_type) handleSetFilter("media", params.media_type);
          }}
          onNearbyClick={(lat, lon) => {
            setLightboxAsset(null);
            handleSetFilter("near", composeNear(String(lat), String(lon), "1"));
          }}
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
        {/* Location, archive and trash are each library's editors'. */}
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
