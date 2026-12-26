import { useCallback, useMemo, useRef, useEffect, useState, useLayoutEffect } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useInfiniteQuery, useQuery, useMutation, useMutationState, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import {
  getProject,
  listProjectAssets,
  updateProject,
  trashProject,
  restoreProjectClips,
  removeAssetsFromProject,
  getProjectVisits,
  ApiError,
} from "../api/client";
import { AskModal } from "../components/AskModal";
import { ClipGrid } from "../components/ClipGrid";
import { ProjectPicker } from "../components/ProjectPicker";
import { ExportButton } from "../components/ExportButton";
import { VisitsPanel } from "../components/VisitsPanel";
import { Lightbox } from "../components/Lightbox";
import { LinkModal } from "../components/LinkModal";
import { LoadFailed } from "../components/LoadFailed";
import { RatePicked, SharePicked } from "../components/SelectionActions";
import { ShareModal, type Shared } from "../components/ShareModal";
import { SelectionToolbar } from "../components/SelectionToolbar";
import { ZoomControl } from "../components/ZoomControl";
import type { AssetPageItem, ProjectAssetsResponse, ProjectItem } from "../api/types";
import { useScrollContainer } from "../context/ScrollContainerContext";
import { daysTaken } from "../lib/format";
import { growingPages } from "../lib/growingPages";
import { groupProjectAssets } from "../lib/groupByDate";
import { useSelection } from "../lib/useSelection";
import { isGone } from "../lib/loadFailure";
import { DEFAULT_ZOOM } from "../lib/gridLayout";
import { loadNextPage } from "../lib/useLoadMore";
import { useLocalStorage } from "../lib/useLocalStorage";
import { useCanEdit, useIsDemo, useMayLink, useRole } from "../lib/useCanEdit";
import { usePageTitle } from "../lib/pageTitle";
import { useNotice } from "../lib/useNotice";
import { useOpenPhoto } from "../lib/useOpenPhoto";
import { useRatings } from "../lib/useRatings";
import { useSearchParamsBatched } from "../lib/useSearchParamsBatched";

/** What a failed change to the project says, as a failed save does (lib/saveFailure in PR 478): the server's
 * reason, what it answered when it gave none (a proxy's page over HTTP/2), or that Lumiverb wasn't reached.
 * Whatever it says, the page is fetched again after it, to show what is so: a change can go through and its
 * answer still go wrong on the way back. */
function actionFailure(what: string, err: unknown): string {
  if (err instanceof ApiError) {
    const reason = err.message.trim();
    return reason ? `Couldn't ${what}: ${reason}` : `Couldn't ${what}: the server answered ${err.status}. Try again.`;
  }
  // fetch rejects with a TypeError when no answer came back.
  if (err instanceof TypeError) return "Couldn't reach Lumiverb. Try again.";
  // Anything else went wrong after an answer, so it may have been done.
  return "Couldn't tell whether that worked. Check before trying again.";
}

const PAGE_SIZE = 200;
const TAKE_DOWN_HELP = "https://docs.lumiverb.io/users-and-roles.html#taking-something-down";

export default function ProjectDetailPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const scroller = useScrollContainer();

  // Project metadata
  const { data: project, isLoading: isProjectLoading, error: projectError, refetch: refetchProject } = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
  });

  // Settings state
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [editName, setEditName] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [editSort, setEditSort] = useState("manual");
  const [editVisibility, setEditVisibility] = useState("private");
  const [visitsOpen, setVisitsOpen] = useState(false);
  const mayLink = useMayLink();
  const [linking, setLinking] = useState(false);
  // An admin's question before taking down what's someone else's.
  const [asking, setAsking] = useState<"private" | "remove" | null>(null);
  const [settingsError, setSettingsError] = useState("");
  // The page can move to another project (Back, Forward) while it stays on screen: settings opened for the one before
  // close then, or a Save would put its name and sort on this one.
  const [settingsFor, setSettingsFor] = useState(projectId);
  if (settingsFor !== projectId) {
    setSettingsFor(projectId);
    setAsking(null);
    setSettingsOpen(false);
    setSettingsError("");
  }
  // The project on screen, for a save or trash that comes back after the page has moved to another: set as soon as
  // React has put a new one on screen, before any answer can be read, and none once the page has gone.
  const shownProjectId = useRef(projectId);
  useLayoutEffect(() => {
    shownProjectId.current = projectId;
    return () => {
      shownProjectId.current = undefined;
    };
  }, [projectId]);


  // Grid state
  const [zoomLevel, setZoomLevel] = useLocalStorage("lv_grid_zoom", DEFAULT_ZOOM);
  const [gridEl, setGridEl] = useState<HTMLDivElement | null>(null);
  // A similar video opened at the scene it was found by (seconds); only while that clip is shown.
  const [similarStart, setSimilarStart] = useState<{ assetId: string; startAt: number } | null>(null);

  // Fetch project assets with infinite query
  const clipsQuery = useInfiniteQuery({
    queryKey: ["project-assets", projectId],
    queryFn: ({ pageParam }) =>
      listProjectAssets(projectId!, pageParam.after, pageParam.limit),
    ...growingPages(PAGE_SIZE),
    enabled: !!projectId,
  });
  const { data, hasNextPage, isLoading: isAssetsLoading } = clipsQuery;

  // Flatten pages into ordered asset list, adapted to AssetPageItem shape
  const orderedAssets: AssetPageItem[] = useMemo(() => {
    if (!data?.pages) return [];
    return data.pages.flatMap((page) =>
      page.items.map((item) => ({
        ...item,
        file_mtime: null,
        content_hash: null,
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
  // The clips in the order the grid shows them, for the lightbox's next and back (and a range's select).
  const shownAssets = useMemo(() => groups.flatMap((group) => group.assets), [groups]);

  const orderedAssetIds = useMemo(
    () => shownAssets.map((a) => a.asset_id),
    [shownAssets],
  );
  const selection = useSelection(orderedAssetIds);
  const [sharing, setSharing] = useState<Shared | null>(null);
  // Nothing stays picked on another project, or in another sort (its days may have no headers there), or being shared.
  const clearSelection = selection.clear;
  useEffect(() => {
    clearSelection();
    setSharing(null);
  }, [projectId, clipsSort, clearSelection]);
  const [pickerAssetIds, setPickerAssetIds] = useState<string[] | null>(null);

  // The open photo, in the address (lib/useOpenPhoto).
  const notice = useNotice();
  const openPhoto = useOpenPhoto({
    address: useSearchParamsBatched(),
    photos: shownAssets,
    hasMore: hasNextPage,
    gridEl,
    say: notice.say,
  });
  const { photos: lightboxAssets, step: stepInViewer } = openPhoto;

  // The person's own ratings of the clips here, and of the open one (a similar clip needn't be in the project).
  const openId = openPhoto.photo?.asset_id;
  const rated = useMemo(() => (openId ? [...orderedAssetIds, openId] : orderedAssetIds), [orderedAssetIds, openId]);
  const canRate = !useIsDemo();
  const { say } = notice;
  const ratingFailed = useCallback((what: string, err: unknown) => say(actionFailure(what, err)), [say]);
  const { ratingsMap, rate, rateSelection } = useRatings(rated, canRate, ratingFailed);

  const handleLightboxNavigate = (index: number) => {
    const asset = lightboxAssets[index];
    if (asset) stepInViewer(asset);
    if (index >= lightboxAssets.length - 20) loadNextPage(clipsQuery);
  };

  // The project (this page's, unless another is named), its clips and the list, as they are now: after a change, or
  // one that may have happened.
  const refreshProject = (id = projectId) => {
    queryClient.invalidateQueries({ queryKey: ["project", id] });
    queryClient.invalidateQueries({ queryKey: ["project-assets", id] });
    queryClient.invalidateQueries({ queryKey: ["projects"] });
    queryClient.invalidateQueries({ queryKey: ["library-people"] }); // which public projects show a library's photos
  };

  // Settings mutations
  const updateMutation = useMutation({
    mutationKey: ["project-save"],
    // To the project it was started for, which the page may have left by the time it comes back.
    mutationFn: ({ id, body }: { id: string; body: Parameters<typeof updateProject>[1] }) => updateProject(id, body),
    onMutate: () => setSettingsError(""),
    onSuccess: async (saved) => {
      // The saved project is the project now: kept at once, so settings opened again straight after show it, and
      // not fetched again, which could bring back the one before. A read still on its way may have started before
      // the save: called off first, or it would put the old one back. By the saved one's id: the page may show
      // another.
      await queryClient.cancelQueries({ queryKey: ["project", saved.project_id] });
      queryClient.setQueryData(["project", saved.project_id], saved);
      // Its settings close once that's kept, unless the page has moved to another project since: those open now
      // are that one's.
      if (saved.project_id === shownProjectId.current) {
        setSettingsOpen(false);
        setSettingsError("");
      }
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      // The clips come in the project's sort: fetched again unless those here came in the saved one and none are on
      // their way (they may come in another).
      const clips = ["project-assets", saved.project_id];
      const cameIn = queryClient.getQueryData<InfiniteData<ProjectAssetsResponse>>(clips)?.pages[0]?.sort_order;
      if (cameIn !== saved.sort_order || queryClient.isFetching({ queryKey: clips }) > 0) {
        queryClient.invalidateQueries({ queryKey: clips });
      }
    },
    // It may have been saved all the same (the answer lost on the way), so its project is read again: if the page
    // has moved on, when it's shown again. Its words go only to its own project's settings.
    onError: (err: unknown, { id }) => {
      refreshProject(id);
      if (id === shownProjectId.current) setSettingsError(actionFailure("save the settings", err));
    },
  });

  // To the trash, then to the list, which offers an undo. A failure is said in the settings, where it was asked.
  // A project now in the trash. Shown: the page goes to the list, which offers an undo. Not shown (the page has moved
  // on): what's kept of it goes, as nothing on screen reads it, so going back to it reads it afresh and finds it gone
  // rather than showing it as it was.
  const trashDone = (trashed: ProjectItem) => {
    queryClient.invalidateQueries({ queryKey: ["projects"] });
    if (trashed.project_id === shownProjectId.current) {
      navigate("/projects", { state: { justTrashed: trashed } });
    } else {
      queryClient.removeQueries({ queryKey: ["project", trashed.project_id] });
      queryClient.removeQueries({ queryKey: ["project-assets", trashed.project_id] });
    }
  };

  const trashMutation = useMutation({
    mutationKey: ["project-trash"],
    // The project it was started for, as the save: the page goes to the list after it only if it still shows it.
    mutationFn: (trashed: ProjectItem) => trashProject(trashed.project_id),
    onMutate: () => setSettingsError(""),
    onSuccess: (_answer, trashed) => trashDone(trashed),
    onError: (err: unknown, trashed) => {
      // Not there any more: an earlier try went through after all (or another tab did it), so it's in the trash.
      if (err instanceof ApiError && err.status === 404 && err.code === "not_found") {
        trashDone(trashed);
        return;
      }
      refreshProject(trashed.project_id);
      if (trashed.project_id === shownProjectId.current) setSettingsError(actionFailure("move it to the trash", err));
    },
  });

  // How many it was asked to restore rides along, so what a failure says doesn't change as the count is fetched again.
  const restoreClipsMutation = useMutation({
    mutationFn: ({ id }: { id: string; count: number }) => restoreProjectClips(id),
    onSuccess: () => refreshProject(),
    onError: () => refreshProject(),
  });

  // The clips it was asked to remove go with it, so its failure is said only while they're still the ones selected.
  const removeMutation = useMutation({
    mutationFn: (assetIds: string[]) => removeAssetsFromProject(projectId!, assetIds),
    onSuccess: () => {
      setAsking(null);
      selection.clear();
      refreshProject();
    },
    onError: () => refreshProject(),
  });
  // Someone else's project, private from now: its owner's alone, so this page has nothing to show the admin.
  const takeDownMutation = useMutation({
    mutationFn: (project: ProjectItem) => updateProject(project.project_id, { visibility: "private" }),
    onSuccess: (_saved, project) => {
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      queryClient.invalidateQueries({ queryKey: ["library-people"] });
      if (project.project_id === shownProjectId.current) navigate("/projects", { state: { madePrivate: project.name } });
      queryClient.removeQueries({ queryKey: ["project", project.project_id] });
      queryClient.removeQueries({ queryKey: ["project-assets", project.project_id] });
    },
    onError: (_err, project) => refreshProject(project.project_id),
  });
  const removeFailed = removeMutation.isError && removeMutation.variables !== undefined
    && removeMutation.variables.length === selection.count && removeMutation.variables.every((id) => selection.has(id));
  // Once the selection is another, the failure is over: choosing the same clips later doesn't bring it back.
  const resetRemove = removeMutation.reset;
  useEffect(() => {
    if (removeMutation.isError && !removeFailed) resetRemove();
  }, [removeMutation.isError, removeFailed, resetRemove]);
  // A change to this project's settings or its trash is on its way: the dialog stays, to say how it went. Another
  // project's, from before the page moved, doesn't hold this one's. Every one on its way counts, not only the last
  // started: one from here may still be out after one started on another project.
  const savingIds = useMutationState({
    filters: { mutationKey: ["project-save"], status: "pending" },
    select: (mutation) => (mutation.state.variables as { id: string } | undefined)?.id,
  });
  const trashingIds = useMutationState({
    filters: { mutationKey: ["project-trash"], status: "pending" },
    select: (mutation) => (mutation.state.variables as ProjectItem | undefined)?.project_id,
  });
  const savingHere = savingIds.includes(projectId);
  const trashingHere = trashingIds.includes(projectId);
  const settingsBusy = savingHere || trashingHere;

  const openSettings = () => {
    if (project) {
      setEditName(project.name);
      setEditDesc(project.description ?? "");
      setEditSort(project.sort_order);
      setEditVisibility(project.visibility);
      setSettingsError("");
    }
    setSettingsOpen(true);
  };

  const handleSettingsSave = (e: React.FormEvent) => {
    e.preventDefault();
    updateMutation.mutate({
      id: projectId!,
      body: {
        name: editName.trim(),
        description: editDesc.trim() || null,
        sort_order: editSort,
        // Only when changed: "public" is an admin's to send, even unchanged.
        ...(editVisibility !== project?.visibility ? { visibility: editVisibility } : {}),
      },
    });
  };

  const trashedClips = project?.trashed_asset_count ?? 0;
  const missingClips = project?.missing_asset_count ?? 0;
  const libraryTrashedClips = project?.library_trashed_asset_count ?? 0;
  const archivedClips = project?.archived_asset_count ?? 0;
  // Making a project public is an admin's, as for a library. Anyone else sees
  // Public only on a project that is public already, to take it down from.
  const role = useRole();
  const isAdmin = role === "admin";
  // Changed by its owner; one from before ownership, which nobody owns, by an account admin (the server's rule).
  // A viewer changes none, one they made while they were an editor included.
  const canEdit = useCanEdit();
  const isOwner = canEdit && (project?.owner_user_id == null ? isAdmin : project?.ownership !== "shared");
  // Someone else's is an admin's to take down, not to change (the server's rule): photos out of it, or all of it.
  const takesDown = isAdmin && !isOwner;
  const wasPublic = project?.visibility === "public";

  usePageTitle(project?.name);

  if (isProjectLoading) {
    return (
      <div className="flex h-full items-center justify-center text-gray-500">
        Loading...
      </div>
    );
  }

  if (!project) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 text-gray-500">
        {projectError && !isGone(projectError) ? (
          <LoadFailed
            what="this project"
            error={projectError}
            onRetry={() => {
              void refetchProject();
              if (clipsQuery.isError) void clipsQuery.refetch();
            }}
          />
        ) : (
          <p>Project not found</p>
        )}
        <Link to="/projects" className="text-indigo-400 hover:text-indigo-300">
          Back to projects
        </Link>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      {/* Header */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-gray-800 px-4 py-3">
        <div className="flex w-full min-w-0 items-center gap-3 sm:w-auto">
          <Link
            to="/projects"
            className="text-sm text-gray-500 hover:text-gray-300"
          >
            Projects
          </Link>
          <span className="text-gray-600">/</span>
          <h1 className="truncate text-lg font-semibold text-gray-100">
            {project.name}
          </h1>
          <span className="shrink-0 text-sm text-gray-500">
            {project.asset_count} {project.asset_count === 1 ? "item" : "items"}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <ZoomControl value={zoomLevel} onChange={setZoomLevel} />
          {canEdit && <ExportButton projectId={project.project_id} />}
          {(isOwner || isAdmin) && (
            <button
              type="button"
              onClick={() => setVisitsOpen(true)}
              className="rounded-lg border border-gray-600 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800/50"
            >
              Visits
            </button>
          )}
          {mayLink && (
            <button
              type="button"
              onClick={() => setLinking(true)}
              aria-label="Link to this project"
              className="rounded-lg border border-gray-600 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800/50"
            >
              Link<span className="hidden sm:inline"> to this</span>
            </button>
          )}
          {isOwner && (
            <button
              type="button"
              onClick={openSettings}
              className="rounded-lg border border-gray-600 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800/50"
            >
              Settings
            </button>
          )}
          {takesDown && (
            <button
              type="button"
              onClick={() => {
                takeDownMutation.reset();
                setAsking("private");
              }}
              className="rounded-lg border border-gray-600 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800/50"
            >
              Make private
            </button>
          )}
        </div>
      </div>

      {/* Description */}
      {project.description && (
        <div className="shrink-0 border-b border-gray-800/50 px-4 py-2">
          <p className="text-sm text-gray-400">{project.description}</p>
        </div>
      )}

      {/* Clips still in the project but not shown: trashed, or files missing. For whoever can do something about it. */}
      {canEdit && (trashedClips > 0 || missingClips > 0 || libraryTrashedClips > 0 || archivedClips > 0) && (
        <div className="shrink-0 border-b border-amber-900/40 bg-amber-950/30 px-4 py-2 text-sm text-amber-200/90">
          <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {trashedClips > 0 && (
              <span>
                {trashedClips === 1 ? "1 clip is" : `${trashedClips} clips are`} in the trash, so
                {trashedClips === 1 ? " it isn't" : " they aren't"} shown or exported.
              </span>
            )}
            {missingClips > 0 && (
              <span>
                {missingClips === 1 ? "1 clip is" : `${missingClips} clips are`} missing from disk and will
                come back when {missingClips === 1 ? "its file does" : "their files do"}.
              </span>
            )}
            {libraryTrashedClips > 0 && (
              <span>
                {libraryTrashedClips === 1 ? "1 clip is" : `${libraryTrashedClips} clips are`} in a library in the
                trash, and {libraryTrashedClips === 1 ? "comes" : "come"} back if the library is restored.
              </span>
            )}
            {archivedClips > 0 && (
              <span>
                {archivedClips === 1 ? "1 clip is" : `${archivedClips} clips are`} archived, so
                {archivedClips === 1 ? " it isn't" : " they aren't"} shown or exported.{" "}
                <Link to="/archive?kind=by_hand" className="underline hover:text-amber-100">
                  Go to Archive
                </Link>
              </span>
            )}
            {trashedClips > 0 && (
              <button
                type="button"
                onClick={() => restoreClipsMutation.mutate({ id: projectId!, count: trashedClips })}
                disabled={restoreClipsMutation.isPending}
                className="rounded-md border border-amber-700/60 px-2.5 py-1 text-xs font-medium text-amber-100 hover:bg-amber-900/40 disabled:opacity-50"
              >
                {trashedClips === 1 ? "Restore it" : "Restore them"}
              </button>
            )}
          </div>
          {/* Apart from the status above, so it's announced once. */}
          {trashedClips > 0 && restoreClipsMutation.isError && (
            <p role="alert" className="mt-1 text-xs text-red-300">
              {actionFailure(restoreClipsMutation.variables?.count === 1 ? "restore it" : "restore them",
                restoreClipsMutation.error)}
            </p>
          )}
        </div>
      )}

      {/* Grid */}
      <div className="flex-1 min-h-0 px-2 py-2">
        {isAssetsLoading ? (
          <div className="flex h-32 items-center justify-center text-gray-500">
            Loading assets...
          </div>
        ) : clipsQuery.isError && !data ? (
          <div className="flex h-32 items-center justify-center">
            <LoadFailed what="what's in this project" error={clipsQuery.error} onRetry={() => void clipsQuery.refetch()} />
          </div>
        ) : orderedAssets.length === 0 ? (
          <div className="flex h-32 items-center justify-center text-gray-500">
            This project is empty.
          </div>
        ) : (
          <ClipGrid
            days={groups}
            zoom={zoomLevel}
            scroller={scroller}
            gridEl={gridEl}
            onGridEl={setGridEl}
            asked={JSON.stringify([projectId, clipsSort])}
            list={clipsQuery}
            tile={(clip) => ({
              rating: ratingsMap[clip.asset_id],
              onFavoriteToggle: canRate && ratingsMap[clip.asset_id]
                ? (id) => rate(id, { favorite: !ratingsMap[id]?.favorite })
                : undefined,
            })}
            onOpen={openPhoto.open}
            selection={selection}
          />
        )}
      </div>

      {/* Lightbox */}
      {openPhoto.photo && (
        <Lightbox
          asset={openPhoto.photo}
          assets={lightboxAssets}
          hasMore={openPhoto.hasMore}
          onClose={openPhoto.close}
          onNavigate={handleLightboxNavigate}
          rating={ratingsMap[openPhoto.photo.asset_id]}
          onRatingChange={canRate && ratingsMap[openPhoto.photo.asset_id] ? rate : undefined}
          onAddToProject={canEdit ? (assetId) => setPickerAssetIds([assetId]) : undefined}
          onSimilarClick={(similarAsset, startAt) => {
            setSimilarStart(startAt != null ? { assetId: similarAsset.asset_id, startAt } : null);
            stepInViewer(similarAsset);
          }}
          startAt={similarStart?.assetId === openPhoto.photo.asset_id ? similarStart.startAt : undefined}
        />
      )}

      {/* Selection toolbar */}
      <SelectionToolbar selection={selection} list={clipsQuery}>
        {canRate && <RatePicked onRate={(update) => void rateSelection(selection.toArray(), update)} />}
        {(canEdit || (mayLink && selection.count === 1)) && <div className="h-4 w-px bg-gray-700" />}
        {canEdit && (
          <button
            type="button"
            onClick={() => setPickerAssetIds(selection.toArray())}
            className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
          >
            Add to project
          </button>
        )}
        {mayLink && (
          <SharePicked
            selection={selection}
            canMakeProject={canEdit}
            onShare={(assetIds) => setSharing({ assetIds, days: daysTaken(shownAssets, assetIds) })}
          />
        )}
        {(isOwner || takesDown) && (
          <button
            type="button"
            onClick={() => {
              if (!takesDown) return removeMutation.mutate(selection.toArray());
              removeMutation.reset();
              setAsking("remove");
            }}
            disabled={removeMutation.isPending}
            className="rounded-lg border border-red-700/50 px-3 py-1.5 text-sm font-medium text-red-400 transition-colors hover:bg-red-900/30 disabled:opacity-50"
          >
            {removeMutation.isPending ? "Removing..." : "Remove from project"}
          </button>
        )}
        {removeFailed && !asking && (
          // Narrow, so a long reason wraps rather than stretching the toolbar across the screen.
          <span role="alert" className="max-w-xs whitespace-normal text-xs text-red-400">
            {actionFailure(selection.count === 1 ? "remove it" : "remove them", removeMutation.error)}
          </span>
        )}
      </SelectionToolbar>

      {/* Project picker */}
      {pickerAssetIds && (
        <ProjectPicker
          assetIds={pickerAssetIds}
          onClose={() => setPickerAssetIds(null)}
          onDone={selection.clear}
        />
      )}
      {sharing && <ShareModal what={sharing} onClose={() => setSharing(null)} onMade={selection.clear} />}

      {asking === "private" && (
        <AskModal
          title={`Make “${project.name}” private?`}
          help={TAKE_DOWN_HELP}
          yes="Make private"
          going="Making it private..."
          busy={takeDownMutation.isPending}
          error={takeDownMutation.isError ? actionFailure("make it private", takeDownMutation.error) : null}
          onYes={() => takeDownMutation.mutate(project)}
          onClose={() => setAsking(null)}
        >
          <p>{wasPublic && "Its public page closes. "}Only its owner will be able to open it, not you.</p>
        </AskModal>
      )}
      {asking === "remove" && (
        <AskModal
          title={`Remove ${selection.count === 1 ? "this" : `these ${selection.count}`} from “${project.name}”?`}
          help={TAKE_DOWN_HELP}
          yes="Remove"
          going="Removing..."
          busy={removeMutation.isPending}
          error={removeFailed
            ? actionFailure(selection.count === 1 ? "remove it" : "remove them", removeMutation.error) : null}
          onYes={() => removeMutation.mutate(selection.toArray())}
          onClose={() => setAsking(null)}
        >
          <p>Only its owner can put {selection.count === 1 ? "it" : "them"} back.</p>
        </AskModal>
      )}

      {/* Settings modal */}
      {settingsOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => { if (!settingsBusy) setSettingsOpen(false); }}
        >
          <div
            className="w-full max-w-md rounded-xl bg-gray-900 p-6 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <h2 className="mb-4 text-lg font-semibold text-gray-100">
              Project settings
            </h2>
            <form onSubmit={handleSettingsSave} className="space-y-4">
              {settingsError && (
                <div role="alert" className="rounded-lg border border-red-800/50 bg-red-900/20 px-3 py-2 text-sm text-red-400">
                  {settingsError}
                </div>
              )}
              <div>
                <label htmlFor="edit-name" className="mb-1 block text-sm text-gray-400">
                  Name
                </label>
                <input
                  id="edit-name"
                  type="text"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  required
                  className="w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-gray-100 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500"
                />
              </div>
              <div>
                <label htmlFor="edit-desc" className="mb-1 block text-sm text-gray-400">
                  Description
                </label>
                <input
                  id="edit-desc"
                  type="text"
                  value={editDesc}
                  onChange={(e) => setEditDesc(e.target.value)}
                  className="w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-gray-100 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500"
                />
              </div>
              <div>
                <label htmlFor="edit-sort" className="mb-1 block text-sm text-gray-400">
                  Sort order
                </label>
                <select
                  id="edit-sort"
                  value={editSort}
                  onChange={(e) => setEditSort(e.target.value)}
                  className="w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-gray-100 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500"
                >
                  <option value="manual">Manual</option>
                  <option value="added_at">Date added</option>
                  <option value="taken_at">Date taken</option>
                </select>
              </div>
              <div>
                <label htmlFor="edit-visibility" className="mb-1 block text-sm text-gray-400">
                  Visibility
                </label>
                <select
                  id="edit-visibility"
                  value={editVisibility}
                  onChange={(e) => setEditVisibility(e.target.value)}
                  className="w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-gray-100 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500"
                >
                  <option value="private">Private (only you)</option>
                  <option value="shared">Shared (all team members)</option>
                  {(isAdmin || wasPublic) && (
                    <option value="public" disabled={!isAdmin}>Public (anyone with link)</option>
                  )}
                </select>
                {editVisibility === "public" && (
                  <p className="mt-1 text-xs text-amber-400">
                    Anyone with the link can view this project without signing in.
                  </p>
                )}
                {role !== undefined && !isAdmin && (
                  <p className="mt-1 text-xs text-gray-500">
                    Only an admin can make a project public
                    {wasPublic ? ", so you can't make it public again once you change this" : ""}.
                  </p>
                )}
              </div>
              <div className="flex items-center justify-between pt-2">
                {isOwner ? (
                  <button
                    type="button"
                    onClick={() => project && trashMutation.mutate(project)}
                    disabled={settingsBusy}
                    className="text-sm text-red-400 hover:text-red-300 disabled:opacity-50"
                  >
                    Move to trash
                  </button>
                ) : (
                  <span />
                )}
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => setSettingsOpen(false)}
                    disabled={settingsBusy}
                    className="rounded-lg border border-gray-600 px-4 py-2 text-sm font-medium text-gray-300 hover:bg-gray-800 disabled:opacity-50"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={settingsBusy || !editName.trim()}
                    className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                  >
                    {savingHere ? "Saving..." : "Save"}
                  </button>
                </div>
              </div>
            </form>

          </div>
        </div>
      )}

      {/* Its visits (ADR-025): its owner's and an account admin's */}
      {linking && (
        <LinkModal what="project" target={{ project_id: project.project_id }} onClose={() => setLinking(false)} />
      )}
      {visitsOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
             onClick={(e) => { if (e.target === e.currentTarget) setVisitsOpen(false); }}>
          <div role="dialog" aria-label="Visits"
               className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-xl border border-gray-700 bg-gray-900 p-5 text-gray-200">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-lg font-semibold">Visits</h2>
              <button type="button" onClick={() => setVisitsOpen(false)} aria-label="Close"
                      className="text-xl leading-none text-gray-400 hover:text-gray-200">×</button>
            </div>
            {project.visibility !== "public" && (
              <p className="mb-3 text-sm text-gray-400">
                This project isn't public now: only what was counted while it was, and its exports, show here.
              </p>
            )}
            <VisitsPanel queryKey={["project-visits", project.project_id]}
                         load={(days) => getProjectVisits(project.project_id, days)} exports />
          </div>
        </div>
      )}
      {notice.ui}
    </div>
  );
}
