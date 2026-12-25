import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, getApiKey, getLibrary, getLibraryRevision, listDirectories } from "../api/client";
import { BrowseView } from "../components/BrowseView";
import { EmptyBrowse } from "../components/EmptyBrowse";
import type { SearchWrite } from "../components/FilterBar";
import { LoadFailed } from "../components/LoadFailed";
import { SaveSearchButton } from "../components/SaveSearchButton";
import { ZoomControl } from "../components/ZoomControl";
import { cameFromQuery } from "../lib/cameFrom";
import { directoriesKey } from "../lib/directoriesKey";
import { DEFAULT_ZOOM } from "../lib/gridLayout";
import { isGone } from "../lib/loadFailure";
import { usePageTitle } from "../lib/pageTitle";
import { searchToSave } from "../lib/savedSearch";
import { useBrowseAddress } from "../lib/useBrowseAddress";
import { useIsDemo } from "../lib/useCanEdit";
import { useLocalStorage } from "../lib/useLocalStorage";
import { useRevisionRefresh } from "../lib/useRevisionRefresh";

/** One library's clips: a person's, or a visitor's when the library is public. */
export default function BrowsePage() {
  const { libraryId } = useParams<{ libraryId: string }>();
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
  // Another library is another page: nothing picked, opened or half typed comes along.
  return <LibraryBrowse key={libraryId} libraryId={libraryId} />;
}

function LibraryBrowse({ libraryId }: { libraryId: string }) {
  const signedIn = Boolean(getApiKey());
  const location = useLocation();
  const navigate = useNavigate();
  const address = useBrowseAddress();
  const folder = address.params.get("path") ?? undefined;
  const setFolder = (path: string | null, how?: SearchWrite) => {
    address.setParams((prev) => {
      const next = new URLSearchParams(prev);
      if (path) next.set("path", path);
      else next.delete("path");
      return next;
    }, how);
  };

  const { data: library, error, refetch } = useQuery({
    queryKey: ["library", libraryId],
    // A visitor's first request says where they came from (ADR-025).
    queryFn: () => getLibrary(libraryId, signedIn ? "" : cameFromQuery()),
    retry: false,
  });
  usePageTitle(library?.name);
  const visitor = !signedIn && library?.is_public === true;
  const mayLook = signedIn || visitor;
  const demo = useIsDemo(signedIn);

  // Signing in comes back here. Signed out, and the library isn't public: straight to it.
  const signIn = `/login?next=${encodeURIComponent(`${location.pathname}${location.search}`)}`;
  const mustSignIn = !signedIn && error instanceof ApiError && error.status === 401;
  useEffect(() => {
    if (mustSignIn) navigate(signIn, { replace: true });
  }, [mustSignIn, signIn, navigate]);

  // Poll the library's revision every 10 seconds: the server bumps it when
  // the library's clips change (another tab, another person, a scan). Then
  // refetch the grid, its facets and the folder counts (the folder tree's
  // top level and every folder open in it), at most every 30
  // seconds while it keeps changing, so a long ingest doesn't reload every
  // loaded page on every poll. Changes made here refresh themselves
  // (useClipActions invalidates everything).
  const queryClient = useQueryClient();
  const { data: now } = useQuery({
    queryKey: ["library-revision", libraryId],
    queryFn: () => getLibraryRevision(libraryId),
    enabled: mayLook,
    refetchInterval: 10_000,
  });
  useRevisionRefresh(`library:${libraryId}`, now?.revision, () => {
    // Every cached grid and facet set, not just this one: a grid across
    // libraries holds this library's clips too. Only the ones on screen
    // refetch now; the rest refetch when next shown.
    void queryClient.invalidateQueries({ queryKey: ["unified-query"] });
    void queryClient.invalidateQueries({ queryKey: ["filtered-facets"] });
    void queryClient.invalidateQueries({ queryKey: ["directories", libraryId] });
  });

  // How many clips the folder has, for "X of Y": its parent's list says.
  const parent = folder?.includes("/") ? folder.slice(0, folder.lastIndexOf("/")) : undefined;
  const { data: siblings } = useQuery({
    queryKey: directoriesKey(libraryId, parent ?? null),
    queryFn: () => listDirectories(libraryId, parent),
    enabled: !!folder && mayLook,
  });

  const [zoom, setZoom] = useLocalStorage("lv_grid_zoom", DEFAULT_ZOOM);
  const [drawerOpen, setDrawerOpen] = useState(false);

  if (mustSignIn) return null;
  // One that was there stays when only asking again failed.
  if (error && (!library || isGone(error))) {
    return (
      <div className="flex flex-col gap-4 p-6">
        {signedIn && (
          <div className="flex items-center gap-2 text-sm text-gray-400">
            <Link to="/" className="hover:text-gray-300">
              Libraries
            </Link>
            <span>/</span>
            <span className="text-gray-300">{library?.name ?? libraryId}</span>
          </div>
        )}
        {isGone(error)
          ? <p role="alert" className="text-sm text-red-400">{error.message}</p>
          : <LoadFailed what="this library" error={error} onRetry={() => void refetch()} />}
      </div>
    );
  }
  // A visitor waits to hear that it's public before anything else is asked for.
  if (!library && !signedIn) return <Loading />;

  let empty: ReactNode = null;
  if (address.filters.length === 0) {
    empty = folder
      ? <EmptyBrowse text="Nothing in this folder" />
      : <EmptyBrowse picture="photo" text="Nothing here yet" hint="Photos and videos appear once the library is scanned." />;
  }

  return (
    <div className="flex flex-col gap-4 px-6 py-6">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2 text-sm text-gray-400 min-w-0">
          <button
            type="button"
            className="md:hidden sideways:flex -ml-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-gray-400 hover:bg-gray-800 hover:text-gray-100"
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
          {visitor ? (
            <h1 className="truncate text-xl font-semibold text-gray-100">
              {folder
                ? <button type="button" onClick={() => setFolder(null)} className="block w-full truncate hover:text-indigo-300">{library.name}</button>
                : library.name}
            </h1>
          ) : (
            <>
              <Link to="/" className="hover:text-gray-300 shrink-0">
                Libraries
              </Link>
              <span>/</span>
              <span className="text-gray-300 truncate">{library?.name ?? ""}</span>
            </>
          )}
          {folder && (
            <>
              <span>/</span>
              <span className="text-gray-500 truncate">{folder}</span>
            </>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-4">
          {/* A search, or a folder: what the page is narrowed to. */}
          {signedIn && !demo && (address.filters.length > 0 || folder) && (
            <SaveSearchButton search={searchToSave(address.params, libraryId)} />
          )}
          <ZoomControl value={zoom} onChange={setZoom} />
          {visitor && (
            <Link to={signIn} className="text-sm text-indigo-400 hover:text-indigo-300">
              Sign in
            </Link>
          )}
        </div>
      </div>

      <BrowseView
        address={address}
        library={{
          id: libraryId,
          folder,
          folderTotal: siblings?.find((d) => d.path === folder)?.asset_count,
          onFolder: setFolder,
          drawerOpen,
          onDrawerClose: () => setDrawerOpen(false),
        }}
        visitor={visitor}
        zoom={zoom}
        empty={empty}
      />
    </div>
  );
}

function Loading() {
  return (
    <div className="animate-pulse space-y-4">
      <div className="h-8 w-48 rounded-sm bg-gray-800" />
      <div className="flex gap-4">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="h-[220px] flex-1 rounded-lg bg-gray-800" />
        ))}
      </div>
    </div>
  );
}
