import { useMemo, useState, useCallback, useRef, useEffect } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, getApiKey, listLibraries, listSavedViews, deleteSavedView, updateSavedView, logout } from "../api/client";
import type { SavedViewItem } from "../api/client";
import { useCanEditClips, useIsDemo } from "../lib/useCanEdit";
import { loadFailure } from "../lib/loadFailure";
import { sameSearch, savedSearchPage, searchToSave } from "../lib/savedSearch";
import { useClipActions } from "../lib/useClipActions";
import { useShowsProjects } from "../lib/useShowsProjects";
import { DirectoryTree } from "./DirectoryTree";
import { AdminAlertDot, ReportsMark } from "./HealthDot";

const SIDEBAR_COLLAPSED_KEY = "lv_sidebar_collapsed";

/** Why renaming or deleting a saved search failed, said under it, as a failed save says it (lib/saveFailure in
 * PR 478): the server's reason, or that it wasn't reached. */
function viewFailure(doing: "rename" | "delete", err: unknown): string {
  const done = doing === "rename" ? "renamed" : "deleted";
  if (err instanceof ApiError) {
    // A proxy's error page over HTTP/2 has no JSON and no status text: no reason at all.
    const reason = err.message.trim();
    return reason ? `Couldn't ${doing} it: ${reason}` : `Couldn't ${doing} it: the server answered ${err.status}. Try again.`;
  }
  // fetch rejects with a TypeError when no answer came back.
  if (err instanceof TypeError) return `Couldn't reach Lumiverb, so it wasn't ${done}. Try again.`;
  // Anything else went wrong after an answer (a page that isn't Lumiverb's), so it may have been done.
  return `Couldn't tell whether it was ${done}.`;
}

/** A failure after an answer, which may have renamed or deleted it: the list is fetched again to show which. */
const mayHaveHappened = (err: unknown) => !(err instanceof ApiError) && !(err instanceof TypeError);

/** A saved search another tab or device already deleted: what was asked is done, or can't be. Lumiverb's own
 * answer, not a proxy's 404 page. */
const isGone = (err: unknown) => err instanceof ApiError && err.status === 404 && err.code === "not_found";

function photoStackIcon() {
  return (
    <svg
      className="h-5 w-5 text-gray-300"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden
    >
      <rect
        x="4"
        y="7"
        width="14"
        height="11"
        rx="2"
        className="stroke-gray-400"
        strokeWidth="1.5"
      />
      <rect
        x="7"
        y="4"
        width="13"
        height="11"
        rx="2"
        className="stroke-gray-500"
        strokeWidth="1.5"
      />
    </svg>
  );
}

function projectsIcon() {
  return (
    <svg
      className="h-5 w-5 text-gray-300"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden
    >
      <rect
        x="3"
        y="3"
        width="8"
        height="8"
        rx="1.5"
        className="stroke-gray-400"
        strokeWidth="1.5"
      />
      <rect
        x="13"
        y="3"
        width="8"
        height="8"
        rx="1.5"
        className="stroke-gray-400"
        strokeWidth="1.5"
      />
      <rect
        x="3"
        y="13"
        width="8"
        height="8"
        rx="1.5"
        className="stroke-gray-400"
        strokeWidth="1.5"
      />
      <rect
        x="13"
        y="13"
        width="8"
        height="8"
        rx="1.5"
        className="stroke-gray-500"
        strokeWidth="1.5"
      />
    </svg>
  );
}

function gearIcon() {
  return (
    <svg
      className="h-4 w-4 text-gray-400"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden
    >
      <path
        d="M10.325 4.317a1.5 1.5 0 0 1 3.35 0l.143.955a1.5 1.5 0 0 0 2.104 1.128l.88-.439a1.5 1.5 0 0 1 2.012.683l.75 1.5a1.5 1.5 0 0 1-.683 2.012l-.88.44a1.5 1.5 0 0 0-1.128 2.103l.439.88a1.5 1.5 0 0 1-.683 2.012l-1.5.75a1.5 1.5 0 0 1-2.012-.683l-.44-.88a1.5 1.5 0 0 0-2.103-1.128l-.88.439a1.5 1.5 0 0 1-2.012-.683l-.75-1.5a1.5 1.5 0 0 1 .683-2.012l.88-.44a1.5 1.5 0 0 0 1.128-2.103l-.439-.88a1.5 1.5 0 0 1 .683-2.012z"
        className="stroke-gray-500"
        strokeWidth="1.3"
      />
      <circle
        cx="12"
        cy="12"
        r="2.5"
        className="stroke-gray-300"
        strokeWidth="1.3"
      />
    </svg>
  );
}

function settingsIcon() {
  return (
    <svg
      className="h-4 w-4 text-gray-400"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden
    >
      <path
        d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"
        className="stroke-gray-500"
        strokeWidth="1.3"
      />
      <circle cx="12" cy="12" r="3" className="stroke-gray-300" strokeWidth="1.3" />
    </svg>
  );
}

function ChevronToggleIcon({ collapsed }: { collapsed: boolean }) {
  return (
    <svg
      className="h-4 w-4 text-gray-400"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden
    >
      <path
        d={collapsed ? "M9 6l6 6-6 6" : "M15 6l-6 6 6 6"}
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export interface SidebarProps {
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onOpenPalette?: () => void;
  /** A yellow or red dot on Admin when the system needs a look (AppShell asks). */
  adminAlert?: "yellow" | "red" | null;
  /** How many reports from visitors wait there. */
  reports?: number;
  /** The Admin link: admins only. */
  showAdmin?: boolean;
}

export function Sidebar({ collapsed, onToggleCollapsed, onOpenPalette, adminAlert = null, reports = 0, showAdmin = false }: SidebarProps) {
  // Trying it as a viewer: no archive, trash or favorites, which a demo server doesn't answer.
  const demo = useIsDemo(Boolean(getApiKey()));
  const showsProjects = useShowsProjects(Boolean(getApiKey()));
  const folderActions = useClipActions();
  const { libraryId } = useParams<{ libraryId: string }>();
  const canEditClips = useCanEditClips(libraryId, Boolean(getApiKey()));
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const activePath = searchParams.get("path");
  // The page as Save search would keep it: the saved search it is, when it's one, is marked.
  const searchHere = location.pathname === "/browse" ? searchToSave(searchParams)
    : libraryId && location.pathname === `/libraries/${libraryId}/browse` ? searchToSave(searchParams, libraryId)
      : null;

  const onNavigate = (path: string | null) => {
    if (!libraryId) return;
    if (path) {
      navigate(
        `/libraries/${libraryId}/browse?path=${encodeURIComponent(path)}`,
      );
    } else {
      navigate(`/libraries/${libraryId}/browse`);
    }
  };

  const { data: libraries, isLoading: isLibrariesLoading, error: librariesError } = useQuery({
    queryKey: ["libraries", false],
    queryFn: () => listLibraries(false),
    refetchInterval: 10_000,
  });

  const isLibrariesRootActive = location.pathname === "/";

  const items = useMemo(
    () => libraries?.filter((lib) => lib.status !== "trashed") ?? [],
    [libraries],
  );

  const showLabels = !collapsed;
  const queryClient = useQueryClient();

  // Saved views
  const { data: savedViewsData } = useQuery({
    queryKey: ["saved-views"],
    queryFn: listSavedViews,
    staleTime: 60_000,
  });
  const savedViews: SavedViewItem[] = savedViewsData?.items ?? [];
  const [menuViewId, setMenuViewId] = useState<string | null>(null);
  const [renamingViewId, setRenamingViewId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  // A rename or delete that failed, said under that saved search until the next try.
  const [viewError, setViewError] = useState<{ viewId: string; text: string } | null>(null);
  // One rename at a time: Enter, then the box losing focus, would send it twice.
  const renaming = useRef(false);
  // The search whose rename was left with Escape: if the rename already sent then fails, that's what was wanted.
  const leftRename = useRef<string | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  // Close menu on click outside
  useEffect(() => {
    if (!menuViewId) return;
    const handler = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuViewId(null);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [menuViewId]);

  const handleDeleteView = useCallback(async (viewId: string) => {
    setMenuViewId(null);
    setViewError(null);
    try {
      await deleteSavedView(viewId);
    } catch (err) {
      if (!isGone(err)) {
        setViewError({ viewId, text: viewFailure("delete", err) });
        if (mayHaveHappened(err)) queryClient.invalidateQueries({ queryKey: ["saved-views"] });
        return;
      }
    }
    queryClient.invalidateQueries({ queryKey: ["saved-views"] });
  }, [queryClient]);

  const handleRenameView = useCallback(async (viewId: string, newName: string, oldName: string) => {
    const name = newName.trim();
    if (!name || renaming.current) return;
    // Closes only this search's box: another may have been opened since.
    const close = () => setRenamingViewId((open) => (open === viewId ? null : open));
    if (name === oldName) {
      close();
      return;
    }
    renaming.current = true;
    setViewError(null);
    try {
      await updateSavedView(viewId, { name });
    } catch (err) {
      // The box stays open with the name typed, to try again or leave with Escape.
      if (!isGone(err)) {
        if (leftRename.current !== viewId) setViewError({ viewId, text: viewFailure("rename", err) });
        if (mayHaveHappened(err)) queryClient.invalidateQueries({ queryKey: ["saved-views"] });
        return;
      }
    } finally {
      renaming.current = false;
    }
    queryClient.invalidateQueries({ queryKey: ["saved-views"] });
    close();
  }, [queryClient]);

  return (
    <aside className="flex h-full flex-col bg-gray-900 border-r border-gray-800 transition-all duration-200">
      <div className="flex items-center gap-2 px-3 py-4">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600/20 text-indigo-300">
          <span className="text-lg font-semibold">Lv</span>
        </div>
        {showLabels && (
          <div className="flex flex-col">
            <span className="text-sm font-semibold tracking-tight text-gray-100">
              Lumiverb
            </span>
            <span className="text-xs text-gray-500">Media library</span>
          </div>
        )}
      </div>

      <div className="border-t border-gray-800" />

      {/* Go to library / command palette trigger */}
      {onOpenPalette && (
        <div className="px-2 pt-2">
          <button
            type="button"
            onClick={onOpenPalette}
            title="Go to library (⌘K)"
            className="flex w-full items-center gap-2 rounded-lg border border-gray-700/50 bg-gray-800/50 px-2 py-1.5 text-xs text-gray-500 transition-colors hover:bg-gray-800 hover:text-gray-300"
            aria-label="Open library switcher"
          >
            <svg
              className="h-3.5 w-3.5 shrink-0"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden
            >
              <circle cx="11" cy="11" r="7" />
              <line x1="16.65" y1="16.65" x2="21" y2="21" />
            </svg>
            {showLabels && (
              <>
                <span className="flex-1 text-left">Go to library</span>
                <kbd className="font-mono text-[10px] text-gray-600">⌘K</kbd>
              </>
            )}
          </button>
        </div>
      )}

      <div className="flex-1 overflow-y-auto px-2 py-3">
        {/* Active library context header */}
        {libraryId && showLabels && (() => {
          const activeName = items.find((l) => l.library_id === libraryId)?.name;
          return activeName ? (
            <div className="mb-2 px-2 py-1.5 border-b border-gray-800/60">
              <p className="text-[10px] font-medium uppercase tracking-wider text-gray-600">
                Current library
              </p>
              <p
                className="mt-0.5 truncate text-xs font-medium text-gray-300"
                title={activeName}
              >
                {activeName}
              </p>
            </div>
          ) : null;
        })()}
        <div className="space-y-1">
          {isLibrariesLoading ? (
            Array.from({ length: 3 }).map((_, i) => (
              <div
                key={i}
                className="flex items-center gap-2 rounded-lg px-2 py-2 animate-pulse"
              >
                <div className="h-2 w-2 rounded-full bg-gray-700" />
                <div className="h-5 w-5 rounded-sm bg-gray-800" />
                {showLabels && (
                  <div className="h-4 flex-1 rounded-sm bg-gray-800" />
                )}
              </div>
            ))
          ) : items.length === 0 ? (
            showLabels && (
              <div className="px-2 py-2 text-xs text-gray-500">
                {/* It asks again by itself, every 10 seconds. */}
                {libraries ? "No libraries yet." : loadFailure("the libraries", librariesError)}
              </div>
            )
          ) : (
            items.map((lib) => {
              const active = lib.library_id === libraryId;
              const isBrowseRoute =
                active &&
                libraryId &&
                location.pathname === `/libraries/${libraryId}/browse`;
              return (
                <div key={lib.library_id}>
                  <Link
                    to={`/libraries/${lib.library_id}/browse`}
                    className={`group flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
                      active && !activePath
                        ? "bg-indigo-600/30 text-indigo-200"
                        : "text-gray-300 hover:bg-gray-800/80"
                    }`}
                  >
                    <span className="h-2 w-2 rounded-full bg-emerald-500" />
                    {photoStackIcon()}
                    {showLabels && (
                      <span className="truncate">{lib.name}</span>
                    )}
                  </Link>
                  {isBrowseRoute && libraryId && (
                    <DirectoryTree
                      libraryId={libraryId}
                      activePath={activePath}
                      onNavigate={onNavigate}
                      onExcludeFolder={
                        canEditClips
                          ? (path) =>
                              navigate(
                                `/libraries/${libraryId}/settings?tab=filters&exclude=${encodeURIComponent(path + "/**")}`,
                              )
                          : undefined
                      }
                      onArchiveFolder={
                        canEditClips ? (path, count) => folderActions.archiveFolder(libraryId, path, count) : undefined
                      }
                    />
                  )}
                </div>
              );
            })
          )}
        </div>

        <div className="mt-3 space-y-1">
          <Link
            to="/"
            className={`flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
              isLibrariesRootActive
                ? "bg-indigo-600/30 text-indigo-200"
                : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
            }`}
          >
            <span className="h-2 w-2 rounded-full bg-gray-500" />
            {photoStackIcon()}
            {showLabels && <span>Manage libraries</span>}
          </Link>
          {showsProjects && (
            <Link
              to="/projects"
              className={`flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
                location.pathname.startsWith("/projects")
                  ? "bg-indigo-600/30 text-indigo-200"
                  : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
              }`}
            >
              <span className="h-2 w-2 rounded-full bg-gray-500" />
              {projectsIcon()}
              {showLabels && <span>Projects</span>}
            </Link>
          )}
          <Link
            to="/people"
            className={`flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
              location.pathname.startsWith("/people")
                ? "bg-indigo-600/30 text-indigo-200"
                : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
            }`}
          >
            <span className="h-2 w-2 rounded-full bg-gray-500" />
            <svg className="h-4 w-4 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M15 19.128a9.38 9.38 0 002.625.372 9.337 9.337 0 004.121-.952 4.125 4.125 0 00-7.533-2.493M15 19.128v-.003c0-1.113-.285-2.16-.786-3.07M15 19.128v.106A12.318 12.318 0 018.624 21c-2.331 0-4.512-.645-6.374-1.766l-.001-.109a6.375 6.375 0 0111.964-3.07M12 6.375a3.375 3.375 0 11-6.75 0 3.375 3.375 0 016.75 0zm8.25 2.25a2.625 2.625 0 11-5.25 0 2.625 2.625 0 015.25 0z" />
            </svg>
            {showLabels && <span>People</span>}
          </Link>
          {!demo && (
            <Link
              to="/archive"
              className={`flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
                location.pathname.startsWith("/archive")
                  ? "bg-indigo-600/30 text-indigo-200"
                  : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
              }`}
            >
              <span className="h-2 w-2 rounded-full bg-gray-500" />
              <svg className="h-4 w-4 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} aria-hidden>
                <path strokeLinecap="round" strokeLinejoin="round" d="M20.25 7.5l-.625 10.632a2.25 2.25 0 01-2.247 2.118H6.622a2.25 2.25 0 01-2.247-2.118L3.75 7.5M10 11.25h4M3.375 7.5h17.25c.621 0 1.125-.504 1.125-1.125v-1.5c0-.621-.504-1.125-1.125-1.125H3.375c-.621 0-1.125.504-1.125 1.125v1.5c0 .621.504 1.125 1.125 1.125z" />
              </svg>
              {showLabels && <span>Archive</span>}
            </Link>
          )}
          {!demo && (
            <Link
              to="/trash"
              className={`flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
                location.pathname.startsWith("/trash")
                  ? "bg-indigo-600/30 text-indigo-200"
                  : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
              }`}
            >
              <span className="h-2 w-2 rounded-full bg-gray-500" />
              <svg className="h-4 w-4 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} aria-hidden>
                <path strokeLinecap="round" strokeLinejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0" />
              </svg>
              {showLabels && <span>Trash</span>}
            </Link>
          )}
        </div>

        {/* Divider between manual curation and automatic views */}
        <div className="border-t border-gray-700/50 mx-2" />

        <div className="px-2 py-1 space-y-1">
          {!demo && (
            <Link
              to="/browse?f=favorite:yes"
              className={`flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
                location.pathname === "/browse" && searchParams.getAll("f").includes("favorite:yes")
                  ? "bg-indigo-600/30 text-indigo-200"
                  : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
              }`}
            >
              <span className="h-2 w-2 rounded-full bg-gray-500" />
              <svg className="h-5 w-5 text-gray-300" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden>
                <path strokeLinecap="round" strokeLinejoin="round" d="M20.84 4.61a5.5 5.5 0 00-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 00-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 000-7.78z" />
              </svg>
              {showLabels && <span>Favorites</span>}
            </Link>
          )}
          {/* Saved searches */}
          {savedViews.map((sv) => {
            const viewPath = savedSearchPage(sv.query_params);
            const isActive = searchHere !== null && sameSearch(searchHere, sv.query_params);
            return (
              <div key={sv.view_id} className="group/sv relative">
                {renamingViewId === sv.view_id ? (
                  <div className="flex items-center gap-1 px-2 py-2">
                    <span className="h-2 w-2 rounded-full bg-gray-500 shrink-0" />
                    <input
                      type="text"
                      aria-label={`New name for ${sv.name}`}
                      value={renameValue}
                      onChange={(e) => {
                        setRenameValue(e.target.value);
                        setViewError(null);
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") handleRenameView(sv.view_id, renameValue, sv.name);
                        if (e.key === "Escape") {
                          leftRename.current = sv.view_id;
                          setRenamingViewId(null);
                          setViewError(null);
                        }
                      }}
                      // Leaving the box saves the name, unless saving it just failed: that stays said, and Enter tries
                      // again.
                      onBlur={() => {
                        if (viewError?.viewId !== sv.view_id) handleRenameView(sv.view_id, renameValue, sv.name);
                      }}
                      autoFocus
                      className="min-w-0 flex-1 rounded-sm border border-gray-600 bg-gray-800 px-1.5 py-0.5 text-sm text-gray-200 focus:border-indigo-500 focus:outline-hidden"
                    />
                  </div>
                ) : (
                  <Link
                    to={viewPath}
                    // Its name also when the sidebar is narrow and shows no words, and on its own: the menu button inside
                    // it has its own.
                    aria-label={sv.name}
                    className={`flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
                      isActive
                        ? "bg-indigo-600/30 text-indigo-200"
                        : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
                    }`}
                  >
                    <span className="h-2 w-2 rounded-full bg-gray-500" />
                    {sv.icon && <span className="text-sm">{sv.icon}</span>}
                    {showLabels && <span className="truncate">{sv.name}</span>}
                    {showLabels && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setMenuViewId(menuViewId === sv.view_id ? null : sv.view_id);
                        }}
                        aria-label={`Rename or delete ${sv.name}`}
                        className="ml-auto shrink-0 rounded-sm p-0.5 text-gray-500 transition-opacity can-hover:opacity-0 hover:text-gray-300 focus-visible:opacity-100 group-hover/sv:opacity-100"
                      >
                        <svg className="h-4 w-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
                          <circle cx="12" cy="5" r="1.5" />
                          <circle cx="12" cy="12" r="1.5" />
                          <circle cx="12" cy="19" r="1.5" />
                        </svg>
                      </button>
                    )}
                  </Link>
                )}
                {/* Context menu */}
                {menuViewId === sv.view_id && (
                  <div
                    ref={menuRef}
                    className="absolute right-0 top-full z-20 w-32 rounded-md border border-gray-700 bg-gray-900 py-1 shadow-lg"
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setMenuViewId(null);
                        setViewError(null);
                        leftRename.current = null;
                        setRenameValue(sv.name);
                        setRenamingViewId(sv.view_id);
                      }}
                      className="flex w-full items-center px-3 py-1.5 text-xs text-gray-300 hover:bg-gray-800"
                    >
                      Rename
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDeleteView(sv.view_id)}
                      className="flex w-full items-center px-3 py-1.5 text-xs text-red-400 hover:bg-gray-800"
                    >
                      Delete
                    </button>
                  </div>
                )}
                {showLabels && viewError?.viewId === sv.view_id && (
                  <p role="alert" className="px-2 pb-1 text-xs text-red-400">{viewError.text}</p>
                )}
              </div>
            );
          })}

          <Link
            to="/browse"
            className={`flex items-center gap-2 rounded-lg px-2 py-3 text-sm transition-colors duration-150 ${
              location.pathname === "/browse" && !location.search
                ? "bg-indigo-600/30 text-indigo-200"
                : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
            }`}
          >
            <span className="h-2 w-2 rounded-full bg-gray-500" />
            <svg className="h-5 w-5 text-gray-300" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden>
              <rect x="3" y="5" width="18" height="14" rx="2" strokeLinecap="round" strokeLinejoin="round" />
              <circle cx="8.5" cy="10.5" r="1.5" />
              <path d="M21 15l-5-5L5 19" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            {showLabels && <span>All photos</span>}
          </Link>
        </div>
      </div>

      <div className="border-t border-gray-800" />

      <div className="px-2 py-2 space-y-1">
        {showAdmin && (
          <Link
            to="/admin"
            className={`flex items-center gap-2 rounded-lg px-2 py-3 text-xs text-gray-400 transition-colors duration-150 hover:bg-gray-800/80 ${
              location.pathname === "/admin" || location.pathname.startsWith("/admin/") ? "bg-indigo-600/20 text-indigo-300" : ""
            }`}
          >
            <span className="relative flex">
              {gearIcon()}
              <AdminAlertDot alert={adminAlert} />
              {!showLabels && <ReportsMark waiting={reports} onIcon />}
            </span>
            {showLabels && <span className="font-medium text-gray-300">Admin</span>}
            {showLabels && <ReportsMark waiting={reports} />}
          </Link>
        )}
        <Link
          to="/settings"
          className={`flex items-center gap-2 rounded-lg px-2 py-3 text-xs text-gray-400 transition-colors duration-150 hover:bg-gray-800/80 ${
            location.pathname.startsWith("/settings") ? "bg-indigo-600/20 text-indigo-300" : ""
          }`}
        >
          {settingsIcon()}
          {showLabels && <span className="font-medium text-gray-300">Settings</span>}
        </Link>
      </div>

      <div className="border-t border-gray-800" />

      <div className="flex items-center justify-between px-2 py-2">
        <button
          type="button"
          onClick={() => {
            logout();
          }}
          className={`flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs text-gray-500 transition-colors hover:bg-gray-800/80 hover:text-gray-300 ${collapsed ? "hidden" : ""}`}
          title="Sign out"
        >
          <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
            <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
            <polyline points="16 17 21 12 16 7" />
            <line x1="21" y1="12" x2="9" y2="12" />
          </svg>
          Sign out
        </button>
        <button
          type="button"
          onClick={() => {
            const next = !collapsed;
            try {
              window.localStorage.setItem(
                SIDEBAR_COLLAPSED_KEY,
                String(next),
              );
            } catch {
              // ignore
            }
            onToggleCollapsed();
          }}
          className="flex h-8 w-8 items-center justify-center rounded-lg border border-gray-700 bg-gray-900/80 text-gray-400 transition-colors duration-150 hover:border-gray-600 hover:bg-gray-800"
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          <ChevronToggleIcon collapsed={collapsed} />
        </button>
      </div>
      {folderActions.ui}
    </aside>
  );
}

