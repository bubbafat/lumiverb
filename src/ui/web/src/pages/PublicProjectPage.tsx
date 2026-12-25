import { useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ClipGrid } from "../components/ClipGrid";
import { Lightbox } from "../components/Lightbox";
import { ApiError } from "../api/client";
import type { AssetPageItem } from "../api/types";
import { apiPath } from "../api/paths";
import { growingPages, type PageAsked } from "../lib/growingPages";
import { cameFromQuery } from "../lib/cameFrom";
import { groupProjectAssets } from "../lib/groupByDate";
import { isGone } from "../lib/loadFailure";
import { DEFAULT_ZOOM } from "../lib/gridLayout";
import { loadNextPage } from "../lib/useLoadMore";
import { usePageTitle } from "../lib/pageTitle";
import { useNotice } from "../lib/useNotice";
import { useOpenPhoto } from "../lib/useOpenPhoto";
import { useSearchParamsBatched } from "../lib/useSearchParamsBatched";

const PAGE_SIZE = 200;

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
  { after, limit }: PageAsked,
): Promise<PublicAssetsResponse> {
  const qs = new URLSearchParams();
  if (after) qs.set("after", after);
  qs.set("limit", String(limit));
  const res = await fetch(`/v1${apiPath`/public/projects/${projectId}/assets`}?${qs.toString()}`);
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json();
}

export default function PublicProjectPage() {
  const { projectId } = useParams<{ projectId: string }>();
  // State, not refs: both mount only after the project loads.
  const [scroller, setScroller] = useState<HTMLDivElement | null>(null);
  const [gridEl, setGridEl] = useState<HTMLDivElement | null>(null);

  const { data: project, isLoading: isProjectLoading, error, refetch: refetchProject } = useQuery({
    queryKey: ["public-project", projectId],
    queryFn: () => fetchPublicProject(projectId!),
    enabled: !!projectId,
  });

  const clipsQuery = useInfiniteQuery({
    queryKey: ["public-project-assets", projectId],
    queryFn: ({ pageParam }) => fetchPublicAssets(projectId!, pageParam),
    ...growingPages(PAGE_SIZE),
    enabled: !!projectId,
  });
  const {
    data,
    hasNextPage,
    isLoading: isAssetsLoading,
    isError: isAssetsError,
    error: assetsError,
    refetch: refetchAssets,
  } = clipsQuery;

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
    () => groupProjectAssets(orderedAssets, clipsSort),
    [orderedAssets, clipsSort],
  );
  // The clips in the order the grid shows them, for the lightbox's next and back.
  const shownAssets = useMemo(() => groups.flatMap((group) => group.assets), [groups]);

  // The open photo, in the address (lib/useOpenPhoto). The project first: its request is the visit that's counted.
  const notice = useNotice();
  const openPhoto = useOpenPhoto({
    address: useSearchParamsBatched(),
    photos: shownAssets,
    hasMore: hasNextPage,
    gridEl,
    ready: !!project,
    say: notice.say,
    isPublic: true,
    publicProjectId: projectId,
  });
  const { photos: lightboxAssets, step: stepInViewer } = openPhoto;

  const handleLightboxNavigate = (index: number) => {
    const asset = lightboxAssets[index];
    if (asset) stepInViewer(asset);
    if (index >= lightboxAssets.length - 20) loadNextPage(clipsQuery);
  };

  usePageTitle(project?.name);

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
      <div ref={setScroller} className="flex-1 overflow-y-auto">
        <div className="px-2 py-2">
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
            <ClipGrid
              days={groups}
              zoom={DEFAULT_ZOOM}
              scroller={scroller}
              gridEl={gridEl}
              onGridEl={setGridEl}
              asked={JSON.stringify([projectId, clipsSort])}
              list={clipsQuery}
              tile={() => ({ isPublic: true, publicProjectId: projectId })}
              onOpen={openPhoto.open}
            />
          )}
        </div>
      </div>

      {/* Lightbox */}
      {openPhoto.photo && (
        <Lightbox
          asset={openPhoto.photo}
          assets={lightboxAssets}
          hasMore={openPhoto.hasMore}
          onClose={openPhoto.close}
          onNavigate={handleLightboxNavigate}
          isPublic
          publicProjectId={projectId}
        />
      )}
      {notice.ui}
    </div>
  );
}
