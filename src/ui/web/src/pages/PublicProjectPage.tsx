import { useMemo, useRef, useEffect, useState, useCallback, useLayoutEffect } from "react";
import { useParams } from "react-router-dom";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { AssetCell } from "../components/AssetCell";
import { Lightbox } from "../components/Lightbox";
import { ApiError } from "../api/client";
import type { AssetPageItem } from "../api/types";
import { apiPath } from "../api/paths";
import { cameFromQuery } from "../lib/cameFrom";
import { groupProjectAssets } from "../lib/groupByDate";
import { buildVirtualRows, buildFixedGridRows, withoutEmptyHeaders } from "../lib/virtualRows";
import type { VirtualRowKind } from "../lib/virtualRows";

const PAGE_SIZE = 200;
const ROW_GAP = 4;
const FIXED_GRID_BREAKPOINT = 700;
const TARGET_ROW_HEIGHT = 220;
const FIXED_CELL_WIDTH = 150;
const CELL_ASPECT_RATIO = 1.0;

interface PublicProjectDetail {
  project_id: string;
  name: string;
  description: string | null;
  cover_asset_id: string | null;
  asset_count: number;
}

interface PublicAssetItem {
  asset_id: string;
  media_type: string;
  width: number | null;
  height: number | null;
  taken_at: string | null;
  duration_sec: number | null;
}

interface PublicAssetsResponse {
  items: PublicAssetItem[];
  next_cursor: string | null;
  /** The sort these clips come in, its owner's choice: manual, added_at or taken_at. */
  sort_order: string;
}

async function fetchPublicProject(projectId: string): Promise<PublicProjectDetail> {
  // Where the visitor came from goes with it (ADR-025).
  const res = await fetch(`/v1${apiPath`/public/projects/${projectId}`}${cameFromQuery()}`);
  // Its status goes with the failure: only a 404 says there's no such public project.
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json();
}

async function fetchPublicAssets(
  projectId: string,
  cursor?: string,
): Promise<PublicAssetsResponse> {
  const qs = new URLSearchParams();
  if (cursor) qs.set("after", cursor);
  qs.set("limit", String(PAGE_SIZE));
  const res = await fetch(`/v1${apiPath`/public/projects/${projectId}/assets`}?${qs.toString()}`);
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json();
}

/** The server's answer for a project that's missing, trashed or no longer public. */
const isGone = (err: unknown) => err instanceof ApiError && err.status === 404;

export default function PublicProjectPage() {
  const { projectId } = useParams<{ projectId: string }>();
  // State, not refs: both mount only after the project loads, and
  // measuring and scroll handling have to start then.
  const [scrollEl, setScrollEl] = useState<HTMLDivElement | null>(null);
  const [gridEl, setGridEl] = useState<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState(0);
  const [lightboxAsset, setLightboxAsset] = useState<AssetPageItem | null>(null);

  const { data: project, isLoading: isProjectLoading, error, refetch: refetchProject } = useQuery({
    queryKey: ["public-project", projectId],
    queryFn: () => fetchPublicProject(projectId!),
    enabled: !!projectId,
  });

  const {
    data,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    isLoading: isAssetsLoading,
    isError: isAssetsError,
    error: assetsError,
    refetch: refetchAssets,
  } = useInfiniteQuery({
    queryKey: ["public-project-assets", projectId],
    queryFn: ({ pageParam }) => fetchPublicAssets(projectId!, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => lastPage?.next_cursor ?? undefined,
    enabled: !!projectId,
  });

  // Adapt public assets to AssetPageItem shape for reuse of grid components
  const orderedAssets: AssetPageItem[] = useMemo(() => {
    if (!data?.pages) return [];
    return data.pages.flatMap((page) =>
      page.items.map((item) => ({
        asset_id: item.asset_id,
        rel_path: "",
        file_size: 0,
        file_mtime: null,
        content_hash: null,
        media_type: item.media_type,
        width: item.width,
        height: item.height,
        taken_at: item.taken_at,
        status: "ready",
        duration_sec: item.duration_sec,
        camera_make: null,
        camera_model: null,
        iso: null,
        aperture: null,
        focal_length: null,
        focal_length_35mm: null,
        lens_model: null,
        flash_fired: null,
        gps_lat: null,
        gps_lon: null,
        created_at: null,
      })),
    );
  }, [data]);

  // As their sort shows them: by day taken, or one flat grid. The sort they came in, not the project's, which may
  // have changed before they came again.
  const clipsSort = data?.pages[0]?.sort_order;
  const groups = useMemo(
    () => groupProjectAssets(orderedAssets, clipsSort, !hasNextPage),
    [orderedAssets, clipsSort, hasNextPage],
  );
  // The clips in the order the grid shows them, for the lightbox's next and back (and a range's select).
  const shownAssets = useMemo(() => groups.flatMap((group) => group.assets), [groups]);

  useLayoutEffect(() => {
    if (!gridEl) return;
    const ro = new ResizeObserver((entries) => {
      setContainerWidth(entries[0]?.contentRect.width ?? 0);
    });
    ro.observe(gridEl);
    return () => ro.disconnect();
  }, [gridEl]);

  const virtualRows: VirtualRowKind[] = useMemo(() => {
    if (containerWidth <= 0) return [];
    if (containerWidth <= FIXED_GRID_BREAKPOINT) {
      const columns = Math.max(2, Math.floor(containerWidth / FIXED_CELL_WIDTH));
      const cellWidth = Math.floor((containerWidth - ROW_GAP * (columns - 1)) / columns);
      const rowHeight = Math.round(cellWidth * CELL_ASPECT_RATIO);
      return withoutEmptyHeaders(buildFixedGridRows(groups, containerWidth, columns, rowHeight, ROW_GAP));
    }
    return withoutEmptyHeaders(buildVirtualRows(groups, containerWidth, TARGET_ROW_HEIGHT, ROW_GAP));
  }, [groups, containerWidth]);

  // A new key function for every new set of rows: the virtualizer only re-reads row heights when its count or key
  // function changes, so a new sort that keeps the row count would otherwise keep the old heights.
  const rowKey = useCallback((index: number) => index, [virtualRows]); // eslint-disable-line react-hooks/exhaustive-deps
  const rowVirtualizer = useVirtualizer({
    count: virtualRows.length,
    getScrollElement: () => scrollEl,
    estimateSize: (i) => virtualRows[i]?.height ?? TARGET_ROW_HEIGHT,
    getItemKey: rowKey,
    overscan: 3,
    gap: ROW_GAP,
  });

  // Infinite scroll
  const hasNextPageRef = useRef(hasNextPage);
  const isFetchingNextPageRef = useRef(isFetchingNextPage);
  hasNextPageRef.current = hasNextPage;
  isFetchingNextPageRef.current = isFetchingNextPage;

  useEffect(() => {
    const el = scrollEl;
    if (!el) return;
    const handleScroll = () => {
      const { scrollHeight, scrollTop, clientHeight } = el;
      if (scrollHeight - scrollTop - clientHeight < 400 && hasNextPageRef.current && !isFetchingNextPageRef.current) {
        fetchNextPage();
      }
    };
    el.addEventListener("scroll", handleScroll, { passive: true });
    return () => el.removeEventListener("scroll", handleScroll);
  }, [scrollEl, fetchNextPage]);

  // A grid that ends within reach without a scroll loads on by itself: one too short to scroll gets no scroll to
  // load on (undated clips held back till the last page can leave it so).
  useEffect(() => {
    if (!scrollEl || !hasNextPage || isFetchingNextPage) return;
    const { scrollHeight, scrollTop, clientHeight } = scrollEl;
    if (scrollHeight - scrollTop - clientHeight < 400) fetchNextPage();
  }, [scrollEl, virtualRows, hasNextPage, isFetchingNextPage, fetchNextPage]);

  const handleAssetClick = useCallback((asset: AssetPageItem) => {
    setLightboxAsset(asset);
  }, []);

  const handleLightboxNavigate = useCallback(
    (index: number) => {
      const asset = shownAssets[index];
      if (asset) setLightboxAsset(asset);
      if (hasNextPage && !isFetchingNextPage && index >= shownAssets.length - 20) {
        fetchNextPage();
      }
    },
    [shownAssets, hasNextPage, isFetchingNextPage, fetchNextPage],
  );

  if (isProjectLoading) {
    return (
      <div className="flex h-screen items-center justify-center bg-gray-950 text-gray-500">
        Loading...
      </div>
    );
  }

  // Only the server's 404 means there's no such public project; anything else (a passing 502, no connection)
  // is a project that didn't load, and may on another try (which shows Loading... again: with nothing loaded,
  // a new try starts over). A project already shown stays up when a later fetch fails (coming back to the tab
  // fetches it again).
  if (error && !project && !isGone(error)) {
    return (
      <div className="flex h-screen flex-col items-center justify-center gap-3 bg-gray-950 text-gray-500">
        <p role="alert">Couldn't load this project.</p>
        <button
          type="button"
          onClick={() => {
            void refetchProject();
            // What's in it, unless it came: a failure there isn't shown under this one.
            if (isAssetsError || !data) void refetchAssets();
          }}
          className="rounded-lg border border-gray-700 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800"
        >
          Try again
        </button>
      </div>
    );
  }

  if (!project || isGone(error) || isGone(assetsError)) {
    return (
      <div className="flex h-screen items-center justify-center bg-gray-950 text-gray-500">
        Project not found
      </div>
    );
  }

  return (
    <div className="flex h-screen flex-col bg-gray-950 text-gray-100">
      {/* Header */}
      <div className="shrink-0 border-b border-gray-800 px-6 py-4">
        <h1 className="text-xl font-semibold">{project.name}</h1>
        {project.description && (
          <p className="mt-1 text-sm text-gray-400">{project.description}</p>
        )}
        <p className="mt-1 text-xs text-gray-600">
          {project.asset_count} {project.asset_count === 1 ? "item" : "items"}
        </p>
      </div>

      {/* Grid */}
      <div ref={setScrollEl} className="flex-1 overflow-y-auto">
        <div ref={setGridEl} className="px-2 py-2">
          {isAssetsLoading ? (
            <div className="flex h-32 items-center justify-center text-gray-500">
              Loading...
            </div>
          ) : orderedAssets.length === 0 && isAssetsError ? (
            // Not "empty": what's in it didn't come.
            <div className="flex h-32 flex-col items-center justify-center gap-3 text-gray-500">
              <p role="alert">Couldn't load what's in this project.</p>
              <button
                type="button"
                onClick={() => void refetchAssets()}
                className="rounded-lg border border-gray-700 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800"
              >
                Try again
              </button>
            </div>
          ) : orderedAssets.length === 0 ? (
            <div className="flex h-32 items-center justify-center text-gray-500">
              This project is empty.
            </div>
          ) : (
            <div
              style={{
                height: rowVirtualizer.getTotalSize(),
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
                  return (
                    <div key={virtualItem.key} style={commonStyle} className="flex items-end">
                      <div className="px-1 py-2 text-sm font-semibold text-gray-400">
                        {vr.label}
                      </div>
                    </div>
                  );
                }

                if (vr.type !== "images") return null; // a search page's More, never here

                const group = groups[vr.groupIndex];
                if (!group) return null;
                const { justifiedRow } = vr;
                let x = 0;

                return (
                  <div key={virtualItem.key} style={commonStyle}>
                    <div
                      className="relative"
                      style={{ height: `${justifiedRow.height}px`, marginTop: `${ROW_GAP}px` }}
                    >
                      {justifiedRow.items.map((itemIndex, idx) => {
                        const asset = group.assets[itemIndex];
                        if (!asset) return null;
                        const width = justifiedRow.widths[idx];
                        const left = x;
                        x += width + ROW_GAP;
                        const aspectRatio = justifiedRow.widths[idx] / justifiedRow.height;

                        return (
                          <div
                            key={asset.asset_id}
                            className="absolute"
                            style={{ left, top: 0, width, height: "100%" }}
                          >
                            <AssetCell
                              asset={asset}
                              onClick={() => handleAssetClick(asset)}
                              aspectRatio={aspectRatio}
                              isPublic
                              publicProjectId={projectId}
                            />
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Lightbox */}
      {lightboxAsset && (
        <Lightbox
          asset={lightboxAsset}
          assets={shownAssets}
          hasMore={hasNextPage}
          onClose={() => setLightboxAsset(null)}
          onNavigate={handleLightboxNavigate}
          isPublic
          publicProjectId={projectId}
        />
      )}
    </div>
  );
}
