import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getFilteredFacets, getTenantSettings, queryAssets, searchRefusal } from "../api/client";
import type { AssetPageItem, BrowseItem } from "../api/types";
import { useScrollContainer } from "../context/ScrollContainerContext";
import { BEST_FIRST } from "../lib/bestMatches";
import { daysTaken, mediaCount } from "../lib/format";
import { groupAssetsByDate } from "../lib/groupByDate";
import { growingPages } from "../lib/growingPages";
import { buildSavedQuery, composeDate, composeNear, type LeafFilter } from "../lib/queryFilter";
import { queryClip } from "../lib/queryClip";
import { useBestMatches } from "../lib/useBestMatches";
import type { BrowseAddress } from "../lib/useBrowseAddress";
import { useCanEdit, useCanEditClips, useIsDemo, useMayLink } from "../lib/useCanEdit";
import { useClipActions } from "../lib/useClipActions";
import { loadNextPage } from "../lib/useLoadMore";
import { LEAVING, useOpenPhoto, withoutPhoto } from "../lib/useOpenPhoto";
import { useRatings } from "../lib/useRatings";
import { useSelection } from "../lib/useSelection";
import { ClipGrid } from "./ClipGrid";
import { EmptyBrowse } from "./EmptyBrowse";
import { FilterBar, type SearchWrite } from "./FilterBar";
import { FolderDrawer } from "./FolderDrawer";
import { Lightbox } from "./Lightbox";
import { LoadFailed } from "./LoadFailed";
import { ProjectPicker } from "./ProjectPicker";
import { SaveSearchAsProjectModal } from "./SaveSearchAsProjectModal";
import { SelectionActions } from "./SelectionActions";
import { SetLocationModal } from "./SetLocationModal";
import { ShareModal, type Shared } from "./ShareModal";

const FIRST_PAGE = 100;

interface BrowseViewProps {
  address: BrowseAddress;
  /** One library's page. None: every library the person has. */
  library?: {
    id: string;
    /** The folder it's narrowed to, and how many clips that has. */
    folder?: string;
    folderTotal?: number;
    onFolder: (path: string | null, how?: SearchWrite) => void;
    /** Its folders, on a phone. */
    drawerOpen: boolean;
    onDrawerClose: () => void;
  };
  /** Someone signed out, looking at a public library: nothing to pick, rate or change, and only by date taken (their
   * cursor can't carry names or EXIF). */
  visitor?: boolean;
  zoom: number;
  /** Said when there's nothing here and no filter to blame for it; null when there is. */
  empty: ReactNode;
}

/**
 * What the library page and All photos share, which is all but their headers: the search and filters, the clips by day,
 * the viewer, and what can be done with the clips picked.
 */
export function BrowseView({ address, library, visitor = false, zoom, empty }: BrowseViewProps) {
  const { params, setParams, filters, direction, setFilter, setSort, clear } = address;
  const libraryId = library?.id;
  const folder = library?.folder;
  const sort = visitor ? "taken_at" : address.sort;
  const signedIn = !visitor;

  // What's asked for: the address's filters within the page's own library and folder.
  const asked = useMemo<LeafFilter[]>(() => {
    if (!libraryId) return filters;
    const within = [...filters.filter((f) => f.type !== "library"), { type: "library", value: libraryId }];
    if (folder && !within.some((f) => f.type === "path")) within.push({ type: "path", value: folder });
    return within;
  }, [filters, libraryId, folder]);
  const isSearch = asked.some((f) => f.type === "query");

  const list = useInfiniteQuery({
    queryKey: ["unified-query", asked, sort, direction],
    queryFn: ({ pageParam }) =>
      queryAssets(asked, {
        sort,
        dir: direction,
        ...pageParam,
        // A search's best matches come apart with its first page, everything it found by date.
        best: isSearch ? BEST_FIRST : undefined,
      }),
    ...growingPages(FIRST_PAGE),
  });
  const { data, error, isLoading, hasNextPage = false } = list;
  const facets = useQuery({
    queryKey: ["filtered-facets", asked],
    queryFn: () => getFilteredFacets(asked),
    staleTime: 30_000,
  });
  // Whether the account lets searches ask its AI machine (Settings › AI): the search box's AI switch.
  const { data: tenantSettings } = useQuery({
    queryKey: ["tenant-settings"], queryFn: getTenantSettings, staleTime: 60_000, enabled: signedIn,
  });

  // By the date they're sorted by. A search's too: everything it found, its best matches apart.
  const clips = useMemo(() => data?.pages.flatMap((p) => (p?.items ?? []).map(queryClip)) ?? [], [data]);
  const days = useMemo(() => groupAssetsByDate(clips, sort), [clips, sort]);
  const inOrder = useMemo(() => days.flatMap((day) => day.assets), [days]);
  const idsInOrder = useMemo(() => inOrder.map((clip) => clip.asset_id), [inOrder]);
  const best = useBestMatches(asked, data?.pages[0]?.best);

  const canEdit = useCanEdit(signedIn);
  // Clips go by their library's role, which can differ from the account's. Across libraries: any of them, and each
  // clip's own in the viewer.
  const canEditClips = useCanEditClips(libraryId, signedIn);
  // Trying it as a viewer: nothing that changes anything (ratings, projects, saved searches) is offered.
  const demo = useIsDemo(signedIn);
  const canRate = signedIn && !demo;
  const canShare = useMayLink(signedIn);

  const selection = useSelection(idsInOrder);
  const clipActions = useClipActions(selection.clear);
  const [sharing, setSharing] = useState<Shared | null>(null);
  // Nothing stays picked on another page or search (opening a photo is neither), or being shared.
  const { pathname } = useLocation();
  const searched = withoutPhoto(params);
  useEffect(() => {
    selection.clear();
    setSharing(null);
  }, [pathname, searched]); // eslint-disable-line react-hooks/exhaustive-deps

  const [addingToProject, setAddingToProject] = useState<string[] | null>(null);
  const [settingLocation, setSettingLocation] = useState<string[] | null>(null);
  const [savingAsProject, setSavingAsProject] = useState(false);

  // The open photo, in the address (lib/useOpenPhoto). It steps through the best matches when opened from them, else
  // through the days.
  const [gridEl, setGridEl] = useState<HTMLDivElement | null>(null);
  const [fromBest, setFromBest] = useState(false);
  const viewer = useOpenPhoto({
    address: [params, setParams],
    photos: fromBest ? best.items : inOrder,
    hasMore: !fromBest && hasNextPage,
    gridEl,
    fromBest,
    isPublic: visitor,
    publicLibraryId: libraryId,
    say: clipActions.say,
  });
  const { photo, photos, open, step, leave } = viewer;
  // A similar video opened at the scene it was found by (seconds); only while that clip is shown.
  const [similarStart, setSimilarStart] = useState<{ assetId: string; startAt: number } | null>(null);
  const openClip = useCallback((clip: AssetPageItem, isBest: boolean) => {
    setFromBest(isBest);
    open(clip);
  }, [open]);
  const stepTo = (index: number) => {
    const clip = photos[index];
    if (clip) step(clip);
    if (!fromBest && index >= photos.length - 20) loadNextPage(list);
  };
  // A click in the viewer that narrows the page: out of the viewer, in the same change of the address.
  const narrowTo = (type: string, value: string | null | undefined) => {
    leave();
    setFilter(type, value ?? null, LEAVING);
  };

  // Every clip whose rating can show: the days', the best matches (the days may not have reached them yet) and the
  // open one (a similar clip can be in neither).
  const openId = photo?.asset_id;
  const rated = useMemo(
    () => [...idsInOrder, ...best.items.map((clip) => clip.asset_id), ...(openId ? [openId] : [])],
    [idsInOrder, best.items, openId],
  );
  const { ratingsMap, rate, rateSelection } = useRatings(rated, canRate, clipActions.fail);

  // A search the server refused is said under the search box, where it's changed.
  const refused = searchRefusal(error);
  const scroller = useScrollContainer();

  let body: ReactNode;
  if (isLoading) {
    body = (
      <div className="flex gap-4">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="h-[220px] flex-1 animate-pulse rounded-lg bg-gray-800" />
        ))}
      </div>
    );
  } else if (error && !data && !refused) {
    body = <LoadFailed what="the photos" error={error} onRetry={() => void list.refetch()} />;
  } else if (clips.length === 0) {
    body = empty || (
      <EmptyBrowse picture="filter" text="Nothing matches your filters">
        <button
          type="button"
          onClick={clear}
          className="mt-4 rounded-md bg-gray-700 px-3 py-1.5 text-xs text-gray-200 hover:bg-gray-600"
        >
          Clear all filters
        </button>
      </EmptyBrowse>
    );
  } else {
    body = (
      <ClipGrid
        days={days}
        best={best}
        zoom={zoom}
        scroller={scroller}
        gridEl={gridEl}
        onGridEl={setGridEl}
        asked={JSON.stringify([asked, sort, direction])}
        list={list}
        tile={(clip) => ({
          isPublic: visitor,
          publicLibraryId: libraryId,
          rating: ratingsMap[clip.asset_id],
          onFavoriteToggle: canRate && ratingsMap[clip.asset_id]
            ? (id) => rate(id, { favorite: !ratingsMap[id]?.favorite })
            : undefined,
          libraryName: libraryId ? undefined : (clip as BrowseItem).library_name,
        })}
        onOpen={openClip}
        onDay={(day) => setFilter("date", composeDate(day, day))}
        wordlessHeader
        selection={signedIn ? selection : undefined}
      />
    );
  }

  return (
    <>
      {library && (
        <FolderDrawer
          libraryId={library.id}
          folder={folder}
          open={library.drawerOpen}
          onClose={library.onDrawerClose}
          onFolder={library.onFolder}
          canEdit={canEditClips}
          onArchive={clipActions.archiveFolder}
        />
      )}
      <FilterBar
        filters={filters}
        sort={address.sort}
        dir={direction}
        onSetFilter={setFilter}
        onSetSort={setSort}
        onClearAll={clear}
        facets={facets.data ?? null}
        onSaveAsProject={canEdit ? () => setSavingAsProject(true) : undefined}
        folder={folder}
        isPublic={visitor}
        searchError={refused}
        understood={data?.pages[0]?.understood ?? null}
        canAssist={canRate && tenantSettings?.assisted_search === true}
      />
      {savingAsProject && (
        <SaveSearchAsProjectModal
          savedQuery={buildSavedQuery(asked, sort, direction)}
          onClose={() => setSavingAsProject(false)}
        />
      )}

      {clips.length > 0 && (
        <p className="text-xs text-gray-500">
          {mediaCount(clips.length, filters.find((f) => f.type === "media")?.value, library?.folderTotal, hasNextPage)}
        </p>
      )}
      {body}

      {photo && (
        <Lightbox
          asset={photo}
          assets={photos}
          hasMore={viewer.hasMore}
          onClose={viewer.close}
          onNavigate={stepTo}
          libraryId={libraryId}
          isPublic={visitor}
          publicLibraryId={libraryId}
          rating={ratingsMap[photo.asset_id]}
          onRatingChange={canRate && ratingsMap[photo.asset_id] ? rate : undefined}
          onAddToProject={canEdit && !demo ? (id) => setAddingToProject([id]) : undefined}
          onArchive={canEditClips ? (id) => {
            viewer.close();
            void clipActions.archive([id]);
          } : undefined}
          onTrash={canEditClips ? (id) => {
            viewer.close();
            clipActions.trash([id]);
          } : undefined}
          onTagClick={(tag) => narrowTo("tag", tag)}
          onDateClick={(day) => narrowTo("date", composeDate(day, day))}
          onNearbyClick={(lat, lon) => narrowTo("near", composeNear(String(lat), String(lon), "1"))}
          onFilterClick={(changes) => {
            for (const [type, value] of Object.entries(changes)) narrowTo(type, value);
          }}
          onPathClick={library && ((path) => {
            leave();
            library.onFolder(path, LEAVING);
          })}
          onSimilarClick={(similar, startAt) => {
            setSimilarStart(startAt != null ? { assetId: similar.asset_id, startAt } : null);
            step(similar);
          }}
          startAt={similarStart?.assetId === photo.asset_id ? similarStart.startAt : undefined}
        />
      )}

      {signedIn && (
        <SelectionActions
          selection={selection}
          list={list}
          canRate={canRate}
          canAddToProject={canEdit}
          canEditClips={canEditClips}
          canShare={canShare}
          clipActions={clipActions}
          onRate={rateSelection}
          onAddToProject={setAddingToProject}
          onSetLocation={setSettingLocation}
          onShare={(assetIds) => setSharing({ assetIds, days: daysTaken(inOrder, assetIds) })}
        />
      )}
      {sharing && (
        <ShareModal
          what={sharing}
          onClose={() => setSharing(null)}
          onMade={selection.clear}
        />
      )}
      {settingLocation && (
        <SetLocationModal
          assetIds={settingLocation}
          nameOf={(id) => inOrder.find((clip) => clip.asset_id === id)?.rel_path.split("/").pop() || id}
          onClose={() => setSettingLocation(null)}
        />
      )}
      {addingToProject && (
        <ProjectPicker
          assetIds={addingToProject}
          onClose={() => setAddingToProject(null)}
          onDone={selection.clear}
        />
      )}
      {clipActions.ui}
    </>
  );
}
