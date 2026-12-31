import { useEffect, useCallback, useMemo, useState, useRef } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { ApiError, findSimilar, listFaces, listPeople, getNearestPeopleForFace, searchPeople, assignFace, unassignFace, updateNote, deleteNote, correctAsset, clearLocations, acceptLocations, uploadTranscript, type SavedNote } from "../api/client";
import { LocationRow } from "./LocationRow";
import { PluginFactsSection } from "./PluginFactsSection";
import { CorrectableTags, CorrectableText } from "./CorrectableFields";
import { NoTranscript, TranscriptActions } from "./TranscriptActions";
import { Deleted } from "./Deleted";
import { LoadFailed } from "./LoadFailed";
import { LinkModal } from "./LinkModal";
import { ReportModal } from "./ReportModal";
import { useCanEditClips, useMayLink } from "../lib/useCanEdit";
import { pressedByKeyboard } from "../lib/pressedByKeyboard";
import { useRemoved } from "../lib/useRemoved";
import TranscriptViewer from "./TranscriptViewer";
import VideoPlayer from "./VideoPlayer";
import { captionsOf } from "../lib/captions";
import { useLocalStorage } from "../lib/useLocalStorage";
import { useAuthenticatedImage } from "../api/useAuthenticatedImage";
import { usePlayback } from "../api/usePlayback";
import { LiveMotion } from "./LiveMotion";
import type { AssetDetail, AssetPageItem, AssetRating, FaceItem, RatingColor, SimilarHit } from "../api/types";
import { FaceCropImage } from "./FaceCropImage";
import { momentLabel, moments } from "../lib/faceMoments";
import { foundBy } from "../lib/foundBy";
import { HeartButton, StarPicker, ColorPicker } from "./RatingControls";
import { basename, formatFileSize, formatDate, formatExposure, formatTakenAt } from "../lib/format";
import { INCOMPLETE_HELP } from "../lib/incomplete";
import { PREVIEW, THUMBNAIL } from "../lib/names";
import { useSideways } from "../lib/sideways";
import { photoName } from "../lib/photoName";
import { photoTitle, usePhotoTitle } from "../lib/pageTitle";
import { useFocusBack } from "../lib/useFocusBack";
import { photoDetail, photoOpenedHere } from "../lib/useOpenPhoto";

/** A button drawn over the photo: white on its own dark disc, so it shows on a white photo too. */
const OVER_PHOTO = "bg-gray-900/60 text-white transition-colors hover:bg-gray-700/80";

/** How long a running slideshow says how to stop it, from its start or the mouse's last move. */
export const SLIDESHOW_HINT_MS = 5000;

interface LightboxProps {
  asset: AssetPageItem;
  assets: AssetPageItem[];
  hasMore?: boolean;
  onClose: () => void;
  onNavigate: (index: number) => void;
  /** A click that narrows the page (a tag, a date, a filter, nearby, a folder): the page closes the viewer itself. */
  onTagClick?: (tag: string) => void;
  /** A similar clip opened; a video found by a scene, at that scene (seconds). */
  onSimilarClick?: (asset: AssetPageItem, startAt?: number) => void;
  onDateClick?: (dateStr: string) => void;
  onNearbyClick?: (lat: number, lon: number) => void;
  /** The page's filters by type (lib/queryFilter), each with the value to narrow to. */
  onFilterClick?: (filters: Record<string, string>) => void;
  /** A folder of its path; `libraryId`: the library it's in, once known. */
  onPathClick?: (path: string, libraryId?: string) => void;
  onAddToProject?: (assetId: string) => void;
  /** Archive this clip (out of sight, kept forever). Left out for people who can't. */
  onArchive?: (assetId: string) => void;
  /** Move this clip to the trash. Left out for people who can't. */
  onTrash?: (assetId: string) => void;
  rating?: AssetRating;
  onRatingChange?: (assetId: string, update: { favorite?: boolean; stars?: number; color?: RatingColor | null }) => void;
  libraryId?: string;
  isPublic?: boolean;
  publicLibraryId?: string;
  /** On a public project's page: the project the clips are shown through. */
  publicProjectId?: string;
  /** Highlight a specific face with a red border (e.g. the clustered face). */
  highlightFaceId?: string;
  /** A video: the seconds to open it at (a person's moment). */
  startAt?: number;
  /** Where in `assets` it is, when a photo can be there more than once (two faces in it, in one group). */
  at?: number;
}

function SimilarThumbnail({
  hit,
  onClick,
  isPublic,
  publicLibraryId,
}: {
  hit: SimilarHit;
  onClick: () => void;
  isPublic?: boolean;
  publicLibraryId?: string;
}) {
  const { url, isLoading } = useAuthenticatedImage(hit.asset_id, THUMBNAIL, {
    isPublic,
    publicLibraryId,
  });
  const filename = basename(hit.rel_path);
  return (
    <button
      type="button"
      onClick={onClick}
      title={hit.library_name || undefined}
      className="group relative aspect-square w-full overflow-hidden rounded-lg bg-gray-800 focus:outline-hidden focus:ring-2 focus:ring-indigo-500"
    >
      {isLoading && (
        <div className="absolute inset-0 animate-pulse bg-gray-700" />
      )}
      {url && (
        <img
          src={url}
          alt={filename}
          className="h-full w-full object-cover transition-opacity group-hover:opacity-80"
        />
      )}
    </button>
  );
}

/** Whether a text field has the focus: keys are typing then, and a slideshow waits (moving on would drop what's
 * typed: a note, a description, a name). */
function isTyping(): boolean {
  const el = document.activeElement as HTMLElement | null;
  return el?.tagName === "INPUT" || el?.tagName === "TEXTAREA" || !!el?.isContentEditable;
}

/**
 * Whether Space is the focused control's own: a video plays or pauses, and a button reached with Tab is pressed. A
 * button clicked with the mouse keeps the focus too, but Space there still means the slideshow.
 */
function takesSpace(el: Element | null): boolean {
  return el instanceof HTMLVideoElement || !!el?.matches("button:focus-visible");
}

/** Why saving or deleting a note failed, said as a failed save says it (lib/saveFailure in PR 478). */
function noteFailure(doing: "save" | "delete", err: unknown): string {
  const done = doing === "save" ? "saved" : "deleted";
  if (err instanceof ApiError) {
    // A proxy's error page over HTTP/2 has no JSON and no status text: no reason at all.
    const reason = err.message.trim();
    return reason ? `Couldn't ${doing} the note: ${reason}`
      : `Couldn't ${doing} the note: the server answered ${err.status}. Try again.`;
  }
  // fetch rejects with a TypeError when no answer came back.
  if (err instanceof TypeError) return `Couldn't reach Lumiverb, so the note wasn't ${done}. Try again.`;
  // Anything else went wrong after an answer, so it may have been done.
  return `Couldn't tell whether the note was ${done}.`;
}

/** The server's no to a note written over one its writer hasn't seen (PUT …/note `replaces`). */
const NOTE_CHANGED = "note_changed";
const NOTE_CHANGED_SAID = {
  save: "Not saved: the note changed while you were writing.",
  delete: "Not deleted: the note changed since you saw it.",
};
// After "Couldn't put it back: " (Deleted).
const ANOTHER_NOTE_SINCE = "Not put back: another note has been written since.";

/** A 409 note_changed's note as the server has it, or null when it didn't say. */
function noteNow(err: ApiError): SavedNote | null {
  const { note, note_author: author, note_updated_at: at } = err.details ?? {};
  const text = (v: unknown): v is string | null => v === null || typeof v === "string";
  return text(note) && text(author) && text(at) ? { note, note_author: author, note_updated_at: at } : null;
}

/** The note on one clip: the Lightbox keys it by the clip, so moving on drops a draft rather than saving it to the
 * next clip. */
function NoteSection({
  asset,
  note,
  noteAuthor,
  noteUpdatedAt,
  loading,
  queryClient,
  readOnly = false,
}: {
  asset: AssetPageItem;
  note: string | null;
  noteAuthor: string | null;
  noteUpdatedAt: string | null;
  loading: boolean;
  queryClient: ReturnType<typeof useQueryClient>;
  /** A public page's visitor: the note shows; nothing to edit. */
  readOnly?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  // The note the editor opened on, by its time (null: none). A note that isn't it any more is shown beside the draft
  // before anything is saved over it.
  const [openedOn, setOpenedOn] = useState<string | null>(null);
  // What's on its way, one at a time (a second click before the page draws again does nothing), and what failed.
  const [busy, setBusy] = useState<"save" | "delete" | null>(null);
  const busyRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  // The note Delete just took away, for a few seconds: Undo saves it again. Not once another note is there.
  const [deleted, setDeleted] = useRemoved<string>(!!note);
  const clip = { queryKey: ["asset", asset.asset_id] };

  const startEdit = () => {
    // Not while a delete is on its way: the note it shows is going.
    if (busyRef.current) return;
    setDraft(note || "");
    setOpenedOn(noteUpdatedAt);
    setError(null);
    setDeleted(null);
    setEditing(true);
  };

  /** The page shows the note the server just said the clip has, without waiting to ask again. */
  const show = (now: SavedNote) =>
    queryClient.setQueriesData<AssetDetail>(clip, (was) => was && {
      ...was, note: now.note, note_author: now.note_author, note_updated_at: now.note_updated_at,
    });

  /** Runs a save or delete; a failure is said and leaves things as they were (the draft kept). */
  const run = async (doing: "save" | "delete", call: () => Promise<SavedNote | void>): Promise<boolean> => {
    if (busyRef.current) return false;
    busyRef.current = true;
    setBusy(doing);
    setError(null);
    try {
      const now = await call();
      // The editor closes onto the note as it now is, not the one before, even when asking again fails.
      if (now && "note_updated_at" in now) {
        show(now);
        setOpenedOn(now.note_updated_at);
      }
      await queryClient.invalidateQueries(clip);
    } catch (err) {
      if (err instanceof ApiError && err.code === NOTE_CHANGED) {
        // Another note is there by now: it's shown (beside the draft, which stays).
        const now = noteNow(err);
        if (now) show(now);
        queryClient.invalidateQueries(clip);
        // Deleted by someone else meanwhile: it's gone, as asked, and there's nothing to say.
        if (!(doing === "delete" && now && !now.note)) setError(NOTE_CHANGED_SAID[doing]);
        return false;
      }
      setError(noteFailure(doing, err));
      // It may have been done: show the note as it is.
      if (!(err instanceof ApiError) && !(err instanceof TypeError)) {
        queryClient.invalidateQueries(clip);
      }
      return false;
    } finally {
      busyRef.current = false;
      setBusy(null);
    }
    return true;
  };

  const save = async () => {
    // Over the note on the page, which is the one the editor opened on or the one shown beside the draft.
    if (await run("save", () => updateNote(asset.asset_id, draft, noteUpdatedAt))) setEditing(false);
  };

  const cancel = () => {
    setEditing(false);
    setError(null);
  };

  const remove = async (byKeyboard: boolean) => {
    // The note on the page and no other: one saved since isn't deleted unseen.
    const text = note;
    if (text && (await run("delete", () => deleteNote(asset.asset_id, noteUpdatedAt)))) {
      setDeleted({ was: text, takeFocus: byKeyboard });
    }
  };

  /** Puts a deleted note back, unless another has been written since: then that one shows, and why. */
  const undoDelete = async (text: string) => {
    try {
      show(await updateNote(asset.asset_id, text, null));
    } catch (err) {
      if (!(err instanceof ApiError && err.code === NOTE_CHANGED)) throw err;
      const now = noteNow(err);
      if (now) show(now);
      setError(ANOTHER_NOTE_SINCE);
    }
    await queryClient.invalidateQueries(clip);
  };

  // The note isn't the one the editor opened on any more (someone else's save, another tab, a late answer).
  const changed = editing && busy !== "save" && noteUpdatedAt !== openedOn;

  return (
    <>
      <hr className="border-gray-700" />
      <div>
        <div className="mb-1 flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wide text-gray-500">
            Notes
            {noteAuthor && noteUpdatedAt && (
              <span className="ml-1 normal-case font-normal">
                · {noteAuthor} · {formatDate(noteUpdatedAt)}
              </span>
            )}
          </span>
          {!readOnly && !editing && note && (
            <div className="flex gap-2">
              <button
                type="button"
                className="text-xs text-indigo-400 hover:text-indigo-300 disabled:opacity-50"
                disabled={busy !== null}
                onClick={startEdit}
              >
                Edit
              </button>
              <button
                type="button"
                className="text-xs text-red-400 hover:text-red-300 disabled:opacity-50"
                disabled={busy !== null}
                onClick={(e) => remove(pressedByKeyboard(e))}
              >
                {busy === "delete" ? "Deleting…" : "Delete"}
              </button>
            </div>
          )}
        </div>
        {loading ? (
          <MetadataSkeleton />
        ) : editing ? (
          <div className="space-y-2">
            <textarea
              className="w-full rounded-sm border border-gray-600 bg-gray-900 p-2 text-sm text-gray-200 placeholder-gray-500 focus:border-indigo-500 focus:outline-hidden resize-y"
              rows={3}
              value={draft}
              onChange={(e) => {
                setDraft(e.target.value);
                setError(null);
              }}
              placeholder="Add a note..."
              aria-label="Note"
              // What's typed while it saves wouldn't be in what's saved.
              readOnly={busy === "save"}
              autoFocus
            />
            {changed && (
              <div role="alert" className="rounded-sm border border-amber-700/60 bg-amber-950/40 p-2 text-xs text-amber-200">
                {note ? (
                  <>
                    <p>
                      {openedOn === null
                        ? "A note was added while you were writing. It says:"
                        : "This note changed while you were writing. It now says:"}
                    </p>
                    <p className="my-1 whitespace-pre-wrap text-gray-200">{note}</p>
                    <p>Save replaces it.</p>
                  </>
                ) : (
                  <p>This note was deleted while you were writing. Save adds yours.</p>
                )}
              </div>
            )}
            {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
            <div className="flex gap-2">
              <button
                type="button"
                className="rounded-sm bg-indigo-600 px-3 py-1 text-xs text-white hover:bg-indigo-500 disabled:opacity-50"
                disabled={busy !== null}
                onClick={save}
              >
                {busy === "save" ? "Saving…" : "Save"}
              </button>
              <button
                type="button"
                className="rounded-sm bg-gray-700 px-3 py-1 text-xs text-gray-300 hover:bg-gray-600 disabled:opacity-50"
                // A save on its way can't be called back: its outcome is said here.
                disabled={busy !== null}
                onClick={cancel}
              >
                Cancel
              </button>
            </div>
          </div>
        ) : note ? (
          <>
            <p
              className={`text-sm text-gray-300 whitespace-pre-wrap ${readOnly ? "" : "cursor-pointer hover:text-gray-200"}`}
              onClick={readOnly ? undefined : startEdit}
            >
              {note}
            </p>
            {error && <p role="alert" className="mt-1 text-xs text-red-400">{error}</p>}
          </>
        ) : readOnly ? null : (
          <button
            type="button"
            className="rounded-sm bg-gray-700/60 px-3 py-1.5 text-xs text-gray-300 hover:bg-indigo-600/40 hover:text-indigo-200 transition-colors"
            onClick={startEdit}
          >
            Add note
          </button>
        )}
        {deleted && !editing && !readOnly && (
          <Deleted
            className="mt-2"
            takeFocus={deleted.takeFocus}
            onUndo={() => undoDelete(deleted.was)}
            onDone={() => setDeleted(null)}
          />
        )}
      </div>
    </>
  );
}

function MetadataSkeleton() {
  return (
    <div className="space-y-3">
      <div className="h-4 w-3/4 animate-pulse rounded-sm bg-gray-700" />
      <div className="h-3 w-full animate-pulse rounded-sm bg-gray-700/80" />
      <div className="h-3 w-1/2 animate-pulse rounded-sm bg-gray-700/80" />
    </div>
  );
}

function FilterLink({
  children,
  filters,
  onFilterClick,
  title,
}: {
  children: React.ReactNode;
  filters: Record<string, string>;
  /** The page's filters by type (lib/queryFilter), each with the value to narrow to. */
  onFilterClick?: (filters: Record<string, string>) => void;
  title?: string;
}) {
  if (!onFilterClick) {
    return <span className="text-gray-300">{children}</span>;
  }
  return (
    <button
      type="button"
      onClick={() => onFilterClick(filters)}
      title={title ?? "Filter by this value"}
      className="text-gray-300 hover:text-indigo-400 hover:underline transition-colors text-left"
    >
      {children}
    </button>
  );
}

export function Lightbox({
  asset,
  assets,
  hasMore = false,
  onClose,
  onNavigate,
  onTagClick,
  onSimilarClick,
  onDateClick,
  onNearbyClick,
  onFilterClick,
  onPathClick,
  onAddToProject: onAddToProjectProp,
  onArchive: onArchiveProp,
  onTrash: onTrashProp,
  rating,
  onRatingChange: onRatingChangeProp,
  libraryId,
  isPublic,
  publicLibraryId,
  publicProjectId,
  highlightFaceId,
  startAt,
  at,
}: LightboxProps) {
  // A visitor can't rate, collect or edit: those are a signed-in person's.
  const onRatingChange = isPublic ? undefined : onRatingChangeProp;
  const onAddToProject = isPublic ? undefined : onAddToProjectProp;
  const onArchive = isPublic ? undefined : onArchiveProp;
  const onTrash = isPublic ? undefined : onTrashProp;
  const navigate = useNavigate();
  const { pathname, state: entryState } = useLocation();
  // Takes the open photo's Back entry, so Back from the person goes to the grid. A photo opened by its link keeps its own.
  // The person whose page this is: that page, behind the viewer.
  const openPerson = (personId: string) => {
    const page = `/people/${personId}`;
    if (page === pathname) onClose();
    else navigate(page, { replace: photoOpenedHere(entryState) });
  };
  const [showSimilar, setShowSimilar] = useState(false);
  const [showFaces, setShowFaces] = useLocalStorage("lv_show_faces", false);
  const [captionsOn, setCaptionsOn] = useLocalStorage("lv_captions", false);
  // Details start open, but closed on a phone held sideways, where they'd take
  // the lower 40% of a screen 320 to 430 tall; they follow the phone as it turns.
  const sideways = useSideways();
  const [metaOpen, setMetaOpen] = useState(!sideways);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [showHints, setShowHints] = useState(true);
  const [slideshowActive, setSlideshowActive] = useState(false);
  const lightboxRef = useRef<HTMLDivElement>(null);
  const hintTimerRef = useRef<number>();
  const slideshowRef = useRef<number>();
  // While a slideshow runs, how to stop it (as a browser says how to leave full screen): shown as it starts and
  // when the mouse moves, gone after a while.
  const [slideshowHint, setSlideshowHint] = useState(false);
  const slideshowHintRef = useRef<number>();

  const currentIndex = at ?? assets.findIndex((a) => a.asset_id === asset.asset_id);
  const hasPrev = currentIndex > 0;
  const hasNext =
    (currentIndex >= 0 && currentIndex < assets.length - 1) ||
    (currentIndex === assets.length - 1 && hasMore);

  // Reset state when asset changes
  useEffect(() => {
    setShowSimilar(false);
  }, [asset.asset_id]);
  useEffect(() => {
    setMetaOpen(!sideways);
  }, [asset.asset_id, sideways]);

  // The viewer takes the focus while it's open, or Enter and Space would press the tile behind it.
  useFocusBack();
  useEffect(() => lightboxRef.current?.focus({ preventScroll: true }), []);

  // Keyboard hint: show for 3s on open, reset on key use
  const resetHintTimer = useCallback(() => {
    setShowHints(true);
    clearTimeout(hintTimerRef.current);
    hintTimerRef.current = window.setTimeout(() => setShowHints(false), 3000);
  }, []);

  useEffect(() => {
    resetHintTimer();
    return () => clearTimeout(hintTimerRef.current);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Slideshow
  useEffect(() => {
    clearInterval(slideshowRef.current);
    if (!slideshowActive) return;
    slideshowRef.current = window.setInterval(() => {
      if (isTyping()) return;
      onNavigate(Math.min(currentIndex + 1, assets.length - 1));
    }, 3000);
    return () => clearInterval(slideshowRef.current);
  }, [slideshowActive, currentIndex, assets.length, onNavigate]);

  const showSlideshowHint = useCallback(() => {
    setSlideshowHint(true);
    clearTimeout(slideshowHintRef.current);
    slideshowHintRef.current = window.setTimeout(() => setSlideshowHint(false), SLIDESHOW_HINT_MS);
  }, []);

  useEffect(() => {
    if (slideshowActive) {
      showSlideshowHint();
    } else {
      clearTimeout(slideshowHintRef.current);
      setSlideshowHint(false);
    }
  }, [slideshowActive, showSlideshowHint]);

  useEffect(() => () => clearTimeout(slideshowHintRef.current), []);

  // Stop slideshow at end
  useEffect(() => {
    if (slideshowActive && currentIndex === assets.length - 1 && !hasMore) {
      setSlideshowActive(false);
    }
  }, [slideshowActive, currentIndex, assets.length, hasMore]);

  // Fullscreen sync
  useEffect(() => {
    const onFsChange = () =>
      setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", onFsChange);
    return () => document.removeEventListener("fullscreenchange", onFsChange);
  }, []);

  const toggleFullscreen = useCallback(() => {
    if (!isFullscreen) {
      // An iPhone has no requestFullscreen on elements: fill the window instead.
      const el = lightboxRef.current;
      if (el && typeof el.requestFullscreen === "function") {
        el.requestFullscreen().catch(() => setIsFullscreen(true));
      } else {
        setIsFullscreen(true);
      }
    } else {
      if (document.fullscreenElement) {
        document.exitFullscreen();
      } else {
        setIsFullscreen(false);
      }
    }
  }, [isFullscreen]);

  const isVideo =
    asset.media_type === "video" || asset.media_type.startsWith("video/");

  // A video's proxy is its still: the player's poster.
  const image = useAuthenticatedImage(asset.asset_id, PREVIEW, {
    isPublic,
    publicLibraryId,
    publicProjectId,
  });
  const playback = usePlayback(asset.asset_id, { enabled: isVideo, isPublic, publicLibraryId, publicProjectId });
  const mediaUrl = isVideo ? playback.src : image.url;
  // The poster settles first, so the player's src never changes for it.
  const mediaLoading = isVideo ? playback.isLoading || image.isLoading : image.isLoading;
  const generating = !isVideo && image.generating;
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const seekVideo =
    isVideo && playback.whole
      ? (seconds: number) => {
          const video = videoRef.current;
          if (!video) return;
          video.currentTime = seconds;
          video.play().catch(() => {});
        }
      : undefined;
  const { data: detail, isLoading: detailLoading, error: detailError, refetch: loadDetail } = useQuery({
    ...photoDetail(asset.asset_id, { isPublic, publicLibraryId, publicProjectId }),
    enabled: !isPublic || !!publicLibraryId || !!publicProjectId,
    refetchInterval: 10_000,
  });
  const captions = useMemo(() => captionsOf(detail?.transcript_srt), [detail?.transcript_srt]);
  // The tab says which day's photo is open (lib/pageTitle), never its file name or place.
  usePhotoTitle(photoTitle(detail?.taken_at ?? asset.taken_at, detail?.media_type ?? asset.media_type));

  // Editors write a description, the text in an image or tags: the one copy,
  // which the machine never replaces (Robert, Oct 9).
  // The clip's own library decides, even on a page across libraries: a role there can differ from the account's.
  const canCorrect = useCanEditClips(detail?.library_id || libraryId, !isPublic) && !isPublic;
  // Its details never loaded: someone who may edit is told so in place of its description, tags and note, with
  // nothing to edit. Shown as having none, a note typed there was saved over the one it has.
  const detailFailed = canCorrect && detail === undefined ? detailError : null;
  const mayLink = useMayLink(!isPublic);
  const [linking, setLinking] = useState(false);
  const [reporting, setReporting] = useState(false);
  const correctionClient = useQueryClient();
  // The clip rides with each save: a save that returns after moving on
  // refreshes the clip it changed, not the one shown by then.
  const correct = useMutation({
    mutationFn: ({ assetId, body }: {
      assetId: string;
      body: { description?: string | null; ocr_text?: string | null; tags?: string[] | null };
    }) => correctAsset(assetId, body),
    onSuccess: (_detail, { assetId }) => correctionClient.invalidateQueries({ queryKey: ["asset", assetId] }),
  });
  const corrected = detail?.corrected ?? [];

  // Where similar clips are looked for: on a library's page in that library, anywhere else in every library the person
  // can see. A visitor's page always names its library. Not offered where the page can't open what's found.
  const similarIn = libraryId ?? publicLibraryId;
  const offersSimilar = !!onSimilarClick && (!isPublic || !!similarIn);
  const { data: similarData, isLoading: similarLoading, isError: similarFailed } = useQuery({
    queryKey: ["similar", asset.asset_id, similarIn ?? null],
    queryFn: () =>
      findSimilar({
        assetId: asset.asset_id,
        libraryId: similarIn,
        limit: 20,
      }),
    enabled: showSimilar && offersSimilar,
  });

  const isImage = !isVideo;
  // How many faces it has: what the page listing it said, else its details.
  const faceCount = asset.face_count ?? detail?.face_count ?? 0;
  // Who's in a photo is for signed-in people: no faces button, key or overlay for visitors.
  const hasFaces = !isPublic && isImage && faceCount > 0;
  // A video's are listed under People, with when they're seen (no boxes: they're from other frames).
  const hasVideoFaces = !isPublic && isVideo && faceCount > 0;

  const queryClient = useQueryClient();

  // A person's own transcript that Remove just took away, for a few seconds: Undo uploads it again. Not over
  // another a person has uploaded since.
  const [transcriptRemoved, setTranscriptRemoved] = useRemoved<{ assetId: string; srt: string; language: string | null }>(
    !!detail?.transcript_srt && detail.transcript_source === "manual",
  );
  useEffect(() => setTranscriptRemoved(null), [asset.asset_id, setTranscriptRemoved]);

  const { data: facesData } = useQuery({
    queryKey: ["faces", asset.asset_id],
    queryFn: () => listFaces(asset.asset_id),
    enabled: (showFaces && hasFaces) || hasVideoFaces,
  });

  // Face assignment popover state
  const [askedFaceId, setAssignFaceId] = useState<string | null>(null);
  // Nobody is asked who it is where they can't say (the clip's library decides, as on the server).
  const assignFaceId = canCorrect ? askedFaceId : null;
  const faceBoxRef = useRef<HTMLDivElement>(null);  // while it's on screen: hiding the faces takes it away too
  const [assignMode, setAssignMode] = useState<"pick" | "name">("pick");
  const [newPersonName, setNewPersonName] = useState("");
  // Typeahead search over the full people list for when the right
  // person isn't in the nearest-by-embedding suggestions (happens on
  // partial profiles, heavy occlusion, or when a person has too few
  // confirmed faces for their centroid to be meaningful).
  const [assignSearch, setAssignSearch] = useState("");
  const [searchResults, setSearchResults] = useState<
    { person_id: string; display_name: string; face_count: number }[]
  >([]);
  const [searching, setSearching] = useState(false);

  const autoOpenedRef = useRef<string | null>(null);
  // Another photo, or another face in it: the popover goes (the effect below opens it for the new face)
  useEffect(() => {
    autoOpenedRef.current = null;
    setAssignFaceId(null);
    setAssignSearch("");
    setSearchResults([]);
  }, [asset.asset_id, highlightFaceId]);

  // Clear search state when popover closes or switches face
  useEffect(() => {
    setAssignSearch("");
    setSearchResults([]);
  }, [assignFaceId]);

  // Debounced typeahead — mirrors PeoplePage cluster-card pattern.
  useEffect(() => {
    if (assignFaceId == null || !assignSearch.trim()) {
      setSearchResults([]);
      setSearching(false);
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
  }, [assignSearch, assignFaceId]);

  // When the lightbox is opened from cluster review (or anywhere else
  // that passes a highlightFaceId), force the face overlay on. The
  // whole point of arriving with a highlighted face is to interact
  // with that one face — without overlays you're staring at a photo
  // with no clickable hit target, and the only escape is the cluster
  // card's "name everything" button. Only kicks once per session
  // since lv_show_faces is in localStorage.
  useEffect(() => {
    if (highlightFaceId && !showFaces && hasFaces) {
      setShowFaces(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlightFaceId, hasFaces]);

  // Once faces have loaded for the current asset, auto-open the
  // assign popover on the highlighted face. This collapses the
  // cluster-review-to-tagged flow from "click face crop → wait →
  // click red border → wait" down to "click face crop → wait → pick
  // a name". Skips when the highlighted face is already named (no
  // need to nag the user about a face that's already done).
  useEffect(() => {
    if (!highlightFaceId || !facesData?.faces) return;
    const target = facesData.faces.find((f) => f.face_id === highlightFaceId);
    if (!target) return;
    const isNamed = target.person != null && target.person.dismissed === false;
    if (isNamed) return;
    // Only auto-open once per (asset, highlightFaceId) pair so the
    // popover doesn't reopen on every render or after the user
    // explicitly closes it.
    const key = `${asset.asset_id}|${highlightFaceId}`;
    if (autoOpenedRef.current === key) return;
    autoOpenedRef.current = key;
    setAssignFaceId(highlightFaceId);
    setAssignMode("pick");
  }, [asset.asset_id, highlightFaceId, facesData]);

  // Per-face nearest-people: ranks named people by cosine distance
  // from the clicked face's embedding to each person's centroid.
  // This is the *signal* the user actually wants in the popover —
  // "who looks like this face?" — and is computed server-side via
  // GET /v1/faces/{face_id}/nearest-people. Limit 8 keeps the
  // popover compact while still surfacing the relevant candidates.
  const { data: nearestForFaceData } = useQuery({
    queryKey: ["nearest-people-for-face", assignFaceId],
    queryFn: () => getNearestPeopleForFace(assignFaceId!, 8),
    enabled: assignFaceId != null,
    staleTime: 60_000,
  });

  // Fallback alphabetical-by-face-count list, used when:
  // - The face has no embedding (nearest endpoint returns empty)
  // - The user is in "Change to:" mode on an already-named face
  // - As a safety net while the nearest query is in flight
  const { data: peopleData } = useQuery({
    queryKey: ["people-for-assign"],
    queryFn: () => listPeople(undefined, 100),
    enabled: assignFaceId != null,
  });

  /// Composite candidate list for the popover. Prefer the nearest-by-
  /// embedding ranking; fall back to the full list if that's empty.
  /// Returns the same shape (PersonItem[]) as listPeople so the JSX
  /// rendering doesn't need to know which source it came from.
  const candidatePeople = (() => {
    const nearest = nearestForFaceData ?? [];
    if (nearest.length > 0) {
      // NearestPersonItem doesn't have representativeFaceId — synthesize
      // a minimal PersonItem-shaped object with the fields the popover
      // actually reads.
      return nearest.map((np) => ({
        person_id: np.person_id,
        display_name: np.display_name,
        face_count: np.face_count,
        representative_face_id: null,
        representative_asset_id: null,
        confirmation_count: 0,
      }));
    }
    return peopleData?.items ?? [];
  })();

  // Tagging the highlighted face moves on after a moment, unless the person did first.
  const movingOn = useRef<number>();
  useEffect(() => () => clearTimeout(movingOn.current), [asset.asset_id, highlightFaceId]);

  const assignMutation = useMutation({
    mutationFn: (opts: { faceId: string } & ({ personId: string } | { newPersonName: string })) => {
      const { faceId, ...rest } = opts;
      return assignFace(faceId, "personId" in rest ? { personId: rest.personId } : { newPersonName: rest.newPersonName });
    },
    onSuccess: (_data, variables) => {
      const taggedHighlight = variables.faceId === highlightFaceId;
      setAssignFaceId(null);
      setNewPersonName("");
      setAssignMode("pick");
      setAssignSearch("");
      setSearchResults([]);
      queryClient.invalidateQueries({ queryKey: ["faces", asset.asset_id] });
      queryClient.invalidateQueries({ queryKey: ["people"] });
      queryClient.invalidateQueries({ queryKey: ["people-for-assign"] });
      // The nearest-people ranking is centroid-based, so an assign
      // shifts the named person's centroid and invalidates every
      // existing per-face ranking. Wipe the whole prefix.
      queryClient.invalidateQueries({ queryKey: ["nearest-people-for-face"] });
      queryClient.invalidateQueries({ queryKey: ["face-clusters"] });
      // Cluster-review face pages are keyed by cluster_id; invalidate
      // the whole prefix so the caller's paginated list reshapes.
      queryClient.invalidateQueries({ queryKey: ["cluster-faces"] });

      // If the user just tagged the *highlighted* face (the one they
      // arrived at from cluster review), advance to the next asset in
      // the lightbox so the cluster visibly "moves along". Brief delay
      // lets them see the red→green transition first. If there's no
      // next asset, close the lightbox entirely.
      if (taggedHighlight) {
        movingOn.current = window.setTimeout(() => {
          if (hasNext) {
            onNavigate(currentIndex + 1);
          } else {
            onClose();
          }
        }, 350);
      }
    },
  });

  const unassignMutation = useMutation({
    mutationFn: (faceId: string) => unassignFace(faceId),
    onSuccess: () => {
      setAssignFaceId(null);
      queryClient.invalidateQueries({ queryKey: ["faces", asset.asset_id] });
      queryClient.invalidateQueries({ queryKey: ["people"] });
      queryClient.invalidateQueries({ queryKey: ["people-for-assign"] });
      queryClient.invalidateQueries({ queryKey: ["face-clusters"] });
    },
  });

  // What a face's popover says: who it is (view, remove, change) or who it might be (pick, search,
  // new person). A photo's face opens it from its box; a video's from its row under People.
  const facePopoverBody = (face: FaceItem, isNamed: boolean) => (
    <>
      {isNamed && assignMode === "pick" ? (
        <div className="space-y-2">
          <p className="text-xs font-bold text-white">{face.person!.display_name}</p>
          <button
            type="button"
            onClick={() => { setAssignFaceId(null); openPerson(face.person!.person_id); }}
            className="w-full rounded-sm px-2 py-1 text-left text-xs text-gray-200 hover:bg-gray-700"
          >
            View person
          </button>
          <button
            type="button"
            onClick={() => unassignMutation.mutate(face.face_id)}
            disabled={unassignMutation.isPending}
            className="w-full rounded-sm px-2 py-1 text-left text-xs text-red-400 hover:bg-gray-700"
          >
            {unassignMutation.isPending ? "Removing..." : "Remove tag"}
          </button>
          <hr className="border-gray-700" />
          <p className="text-xs text-gray-500">Change to:</p>
          {candidatePeople.filter((p) => p.person_id !== face.person!.person_id).length > 0 && (
            <div className="max-h-24 space-y-1 overflow-y-auto">
              {candidatePeople
                .filter((p) => p.person_id !== face.person!.person_id)
                .map((p) => (
                  <button
                    key={p.person_id}
                    type="button"
                    onClick={async () => {
                      await unassignFace(face.face_id);
                      assignMutation.mutate({ faceId: face.face_id, personId: p.person_id });
                    }}
                    disabled={assignMutation.isPending}
                    className="w-full rounded-sm px-2 py-1 text-left text-xs text-gray-200 hover:bg-gray-700"
                  >
                    {p.display_name} <span className="text-gray-500">({p.face_count})</span>
                  </button>
                ))}
            </div>
          )}
          {/* Search the full people list — nearest-by-
              embedding only surfaces the top 8, so we
              need a way to reach everyone else. */}
          <div className="relative">
            <input
              type="text"
              value={assignSearch}
              onChange={(e) => setAssignSearch(e.target.value)}
              placeholder="Search by name..."
              className="w-full rounded-sm border border-gray-600 bg-gray-900 px-2 py-1 text-xs text-white focus:border-indigo-500 focus:outline-hidden"
            />
            {assignSearch.trim() && searchResults.length > 0 && (
              <div className="absolute left-0 right-0 top-full z-10 mt-1 max-h-40 overflow-y-auto rounded-sm border border-gray-600 bg-gray-900 shadow-lg">
                {searchResults
                  .filter((p) => p.person_id !== face.person!.person_id)
                  .map((p) => (
                    <button
                      key={p.person_id}
                      type="button"
                      onClick={async () => {
                        await unassignFace(face.face_id);
                        assignMutation.mutate({ faceId: face.face_id, personId: p.person_id });
                      }}
                      disabled={assignMutation.isPending}
                      className="block w-full px-2 py-1 text-left text-xs text-gray-200 hover:bg-indigo-600 hover:text-white disabled:opacity-50"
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
          {unassignMutation.isError && (
            <p className="mt-1 text-xs text-red-400">{unassignMutation.error?.message ?? "Failed"}</p>
          )}
        </div>
      ) : assignMode === "pick" ? (
        <div className="space-y-2">
          <p className="text-xs font-medium text-gray-300">Who is this?</p>
          {candidatePeople.length > 0 && (
            <div className="max-h-32 space-y-1 overflow-y-auto">
              {candidatePeople.map((p) => (
                <button
                  key={p.person_id}
                  type="button"
                  onClick={() => assignMutation.mutate({ faceId: face.face_id, personId: p.person_id })}
                  disabled={assignMutation.isPending}
                  className="w-full rounded-sm px-2 py-1 text-left text-xs text-gray-200 hover:bg-gray-700"
                >
                  {p.display_name} <span className="text-gray-500">({p.face_count})</span>
                </button>
              ))}
            </div>
          )}
          {/* Search the full people list — the
              nearest ranking only surfaces the top 8,
              so partial profiles / occluded faces
              need a name escape hatch. */}
          <div className="relative">
            <input
              type="text"
              value={assignSearch}
              onChange={(e) => setAssignSearch(e.target.value)}
              placeholder="Search by name..."
              className="w-full rounded-sm border border-gray-600 bg-gray-900 px-2 py-1 text-xs text-white focus:border-indigo-500 focus:outline-hidden"
            />
            {assignSearch.trim() && searchResults.length > 0 && (
              <div className="absolute left-0 right-0 top-full z-10 mt-1 max-h-40 overflow-y-auto rounded-sm border border-gray-600 bg-gray-900 shadow-lg">
                {searchResults.map((p) => (
                  <button
                    key={p.person_id}
                    type="button"
                    onClick={() => assignMutation.mutate({ faceId: face.face_id, personId: p.person_id })}
                    disabled={assignMutation.isPending}
                    className="block w-full px-2 py-1 text-left text-xs text-gray-200 hover:bg-indigo-600 hover:text-white disabled:opacity-50"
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
            onClick={() => setAssignMode("name")}
            className="w-full rounded-lg border border-dashed border-gray-600 px-2 py-1.5 text-xs text-indigo-400 hover:border-indigo-500 hover:text-indigo-300"
          >
            + New person
          </button>
        </div>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (newPersonName.trim()) {
              assignMutation.mutate({ faceId: face.face_id, newPersonName: newPersonName.trim() });
            }
          }}
          className="space-y-2"
        >
          <p className="text-xs font-medium text-gray-300">New person name</p>
          <input
            type="text"
            value={newPersonName}
            onChange={(e) => setNewPersonName(e.target.value)}
            placeholder="Enter name..."
            className="w-full rounded-lg border border-gray-600 bg-gray-900 px-2 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-hidden"
            autoFocus
          />
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={assignMutation.isPending || !newPersonName.trim()}
              className="flex-1 rounded-lg bg-indigo-600 px-2 py-1 text-xs text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {assignMutation.isPending ? "..." : "Create"}
            </button>
            <button
              type="button"
              onClick={() => setAssignMode("pick")}
              className="rounded-lg border border-gray-600 px-2 py-1 text-xs text-gray-400 hover:text-white"
            >
              Back
            </button>
          </div>
        </form>
      )}
      {assignMutation.isError && (
        <p className="mt-1 text-xs text-red-400">{assignMutation.error?.message ?? "Failed"}</p>
      )}
    </>
  );

  const handleKeyDown = useCallback(
    (e: KeyboardEvent) => {
      // The browser's own shortcuts (Cmd+F, Ctrl+1), and a box open over the viewer, which has the keys.
      if (e.metaKey || e.ctrlKey || e.altKey || document.querySelector('[aria-modal="true"]')) return;
      if (e.isComposing) return;  // Escape there drops the half-typed word
      if (e.key === "Escape" && faceBoxRef.current) {
        setAssignFaceId(null);  // naming a face: only that closes
        lightboxRef.current?.focus({ preventScroll: true });
        return;
      }
      if (isTyping()) return;

      switch (e.key) {
        case "Escape":
          if (isFullscreen) {
            toggleFullscreen();
          } else {
            onClose();
          }
          break;
        case "ArrowLeft":
          if (hasPrev) {
            setSlideshowActive(false);
            onNavigate(currentIndex - 1);
            resetHintTimer();
          }
          break;
        case "ArrowRight":
          if (hasNext) {
            setSlideshowActive(false);
            onNavigate(currentIndex + 1);
            resetHintTimer();
          }
          break;
        case "d":
          if (hasFaces) setShowFaces(!showFaces);
          break;
        case "c":
          if (captions.length > 0) setCaptionsOn(!captionsOn);
          break;
        case "f":
          // f = toggle favorite (Lightroom convention); Shift+F = fullscreen
          if (onRatingChange) {
            onRatingChange(asset.asset_id, { favorite: !(rating?.favorite ?? false) });
          }
          break;
        case "F":
          toggleFullscreen();
          break;
        case "1": case "2": case "3": case "4": case "5":
          if (onRatingChange) {
            const n = Number(e.key);
            onRatingChange(asset.asset_id, { stars: n === (rating?.stars ?? 0) ? 0 : n });
          }
          break;
        case "0":
          if (onRatingChange) {
            onRatingChange(asset.asset_id, { stars: 0 });
          }
          break;
        case "6": case "7": case "8": case "9": {
          if (onRatingChange) {
            const colorMap: Record<string, string> = { "6": "red", "7": "orange", "8": "yellow", "9": "green" };
            const c = colorMap[e.key] as import("../api/types").RatingColor;
            onRatingChange(asset.asset_id, { color: c === (rating?.color ?? null) ? null : c });
          }
          break;
        }
        case "`":
          if (onRatingChange) {
            onRatingChange(asset.asset_id, { color: null });
          }
          break;
        case " ":
          if (!slideshowActive && takesSpace(document.activeElement)) break;
          e.preventDefault();
          setSlideshowActive((a) => !a);
          resetHintTimer();
          break;
        case "?":
          setShowHints((h) => {
            clearTimeout(hintTimerRef.current);
            return !h;
          });
          break;
        default:
          resetHintTimer();
      }
    },
    [
      onClose,
      onNavigate,
      hasPrev,
      hasNext,
      currentIndex,
      isFullscreen,
      toggleFullscreen,
      resetHintTimer,
      onRatingChange,
      asset.asset_id,
      rating,
      hasFaces,
      showFaces,
      captions,
      captionsOn,
      slideshowActive,
    ],
  );

  useEffect(() => {
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [handleKeyDown]);

  const filename = basename(asset.rel_path);
  // In a search: what found it, and where in a video (a scene, or where it's said) it opens.
  const found = foundBy(asset.search_context, isVideo);
  // A person's location: clear it, or take a suggestion (editors only).
  const [locationBusy, setLocationBusy] = useState(false);
  const [locationError, setLocationError] = useState<string | null>(null);
  const changeLocation = (fn: () => Promise<unknown>) => {
    setLocationBusy(true);
    setLocationError(null);
    fn()
      .then(() => queryClient.invalidateQueries({ queryKey: ["asset", asset.asset_id] }))
      .catch((err) => setLocationError(err instanceof Error ? err.message : String(err)))
      .finally(() => setLocationBusy(false));
  };

  return (
    <div
      ref={lightboxRef}
      data-lightbox="true"
      role="dialog"
      aria-label={filename}
      tabIndex={-1}
      className={`fixed inset-0 z-50 flex outline-hidden bg-black/90 ${isFullscreen ? "bg-black" : ""}`}
      onMouseMove={slideshowActive ? showSlideshowHint : undefined}
    >
      {/* Slideshow progress bar */}
      {slideshowActive && (
        <div className="absolute top-0 inset-x-0 h-0.5 bg-gray-800 z-10">
          <div
            key={`${asset.asset_id}-slideshow`}
            className="h-full bg-indigo-500 animate-lv-progress motion-reduce:hidden"
          />
        </div>
      )}

      {/* While a slideshow runs: how to stop it */}
      {slideshowActive && (
        <div
          className={`pointer-events-none absolute inset-x-0 top-6 z-20 flex justify-center px-4 transition-opacity duration-500 motion-reduce:transition-none ${
            slideshowHint ? "opacity-100" : "opacity-0"
          }`}
          role="status"
          aria-hidden={!slideshowHint}
        >
          <div className="rounded-full bg-black/75 px-4 py-2 text-sm text-gray-200 shadow-lg backdrop-blur-xs">
            Slideshow on · press <kbd className="rounded-sm border border-gray-500 px-1.5 font-mono text-xs">Space</kbd> to stop
          </div>
        </div>
      )}

      {/* Header buttons */}
      <div className="absolute right-4 top-4 z-10 mt-safe mr-safe flex items-center gap-2">
        {/* Fullscreen toggle */}
        <button
          type="button"
          onClick={toggleFullscreen}
          className={`flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full p-2 ${OVER_PHOTO}`}
          aria-label={isFullscreen ? "Exit fullscreen" : "Enter fullscreen"}
        >
          {isFullscreen ? (
            <svg className="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              <path d="M8 3v3a2 2 0 0 1-2 2H3m18 0h-3a2 2 0 0 1-2-2V3m0 18v-3a2 2 0 0 1 2-2h3M3 16h3a2 2 0 0 1 2 2v3" />
            </svg>
          ) : (
            <svg className="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              <path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3" />
            </svg>
          )}
        </button>
        {/* Close */}
        <button
          type="button"
          onClick={onClose}
          className={`flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full p-2 text-2xl leading-none ${OVER_PHOTO}`}
          aria-label="Close"
        >
          ×
        </button>
      </div>

      {/* Two-column layout */}
      <div className="flex w-full flex-col overflow-y-auto lg:flex-row lg:overflow-visible">
        {/* Left: image */}
        <div className="relative flex flex-none items-center justify-center p-4 lg:flex-1 lg:p-8 lg:min-h-0">
          <div className="relative flex max-h-full min-h-0 flex-1 items-center justify-center">
            {mediaLoading ? (
              <div className="flex h-64 w-64 items-center justify-center">
                <div
                  className="h-12 w-12 animate-spin rounded-full border-2 border-white/30 border-t-white"
                  aria-hidden
                />
              </div>
            ) : generating ? (
              <div className="flex flex-col items-center gap-3 text-gray-400">
                <svg
                  className="h-12 w-12"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  aria-hidden
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={1.5}
                    d="M15 10l4.553-2.277A1 1 0 0121 8.618v6.764a1 1 0 01-1.447.894L15 14M3 8a2 2 0 012-2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2V8z"
                  />
                </svg>
                <span className="text-sm">Preview generating…</span>
              </div>
            ) : mediaUrl && isVideo ? (
              <VideoPlayer
                key={asset.asset_id}
                src={mediaUrl}
                poster={image.url ?? undefined}
                source={playback.source}
                whole={playback.whole}
                maxSeconds={playback.maxSeconds}
                videoRef={videoRef}
                onRenew={playback.renew}
                failed={playback.failed}
                fill={isFullscreen}
                startAt={startAt ?? found?.startAt ?? undefined}
                captions={captions}
                language={detail?.transcript_language}
                captionsOn={captionsOn}
                onCaptions={setCaptionsOn}
              />
            ) : mediaUrl ? (
              <div className="relative inline-block">
                <img
                  src={mediaUrl}
                  alt={photoName(asset)}
                  className={`max-w-full object-contain ${isFullscreen ? "max-h-[calc(100svh-4rem)]" : "max-h-[55svh] lg:max-h-[calc(100svh-4rem)] sideways:max-h-[calc(100svh-5.5rem)]"}`}
                />
                {detail?.live_photo && (
                  <LiveMotion
                    key={asset.asset_id}
                    assetId={asset.asset_id}
                    isPublic={isPublic}
                    publicLibraryId={publicLibraryId}
                    publicProjectId={publicProjectId}
                  />
                )}
                {showFaces && facesData?.faces.map((face) => {
                  if (!face.bounding_box) return null;
                  const isHighlighted = highlightFaceId === face.face_id;
                  const isDismissed = face.person?.dismissed === true;
                  const isNamed = face.person != null && !isDismissed;
                  // Named beats highlighted: once the cluster-review
                  // face has been tagged, it should flash green even
                  // before the lightbox auto-advances — otherwise the
                  // success state is invisible.
                  const borderColor = isNamed ? "border-emerald-400" : isHighlighted ? "border-red-500" : isDismissed ? "border-gray-500" : "border-white";
                  const isPopoverTarget = assignFaceId === face.face_id;
                  // Auto-flip the popover anchor based on which side
                  // of the face has the most room. The previous
                  // heuristic (anchor above when faceBottom > 0.55)
                  // was wrong for tall faces near the top of the
                  // image — a face spanning y=0.05..0.75 would anchor
                  // above and clip off the *top* of the screen because
                  // there was no room above. Compare room-above to
                  // room-below directly and pick the larger; do the
                  // same horizontally. The popover also gets
                  // max-h-[80vh] overflow-y-auto so when neither side
                  // has enough room (very large face) the contents
                  // scroll inside the viewport instead of clipping.
                  const roomAbove = face.bounding_box.y;
                  const roomBelow = 1 - (face.bounding_box.y + face.bounding_box.h);
                  const roomLeft = face.bounding_box.x;
                  const roomRight = 1 - (face.bounding_box.x + face.bounding_box.w);
                  const anchorAbove = roomAbove > roomBelow;
                  const anchorRight = roomLeft > roomRight;
                  const popoverAnchorClass = [
                    anchorRight ? "right-0" : "left-0",
                    anchorAbove ? "bottom-full mb-1" : "top-full mt-1",
                  ].join(" ");
                  return (
                    <div
                      key={face.face_id}
                      className={`absolute border-2 ${borderColor} rounded-sm ${canCorrect || isNamed ? "cursor-pointer" : ""}`}
                      style={{
                        left: `${face.bounding_box.x * 100}%`,
                        top: `${face.bounding_box.y * 100}%`,
                        width: `${face.bounding_box.w * 100}%`,
                        height: `${face.bounding_box.h * 100}%`,
                      }}
                      onClick={(e) => {
                        e.stopPropagation();
                        // Tagging faces needs an editor, as on the server: a
                        // viewer's click only opens the person, if there is one.
                        if (!canCorrect) {
                          if (isNamed) openPerson(face.person!.person_id);
                          return;
                        }
                        setAssignFaceId(isPopoverTarget ? null : face.face_id);
                        setAssignMode("pick");
                        setNewPersonName("");
                      }}
                    >
                      {isNamed && (
                        <span className="absolute -bottom-5 left-0 whitespace-nowrap rounded-sm bg-black/70 px-1 text-xs text-white">
                          {face.person!.display_name}
                        </span>
                      )}
                      {/* Face popover — assign (unidentified) or manage (identified) */}
                      {isPopoverTarget && (
                        <div
                          ref={faceBoxRef}
                          className={`absolute z-50 w-64 max-h-[80vh] overflow-y-auto rounded-lg border border-gray-600 bg-gray-800 p-3 shadow-xl ${popoverAnchorClass}`}
                          onClick={(e) => e.stopPropagation()}
                        >
                          {facePopoverBody(face, isNamed)}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="text-gray-500">
                {isVideo ? "Preview unavailable" : "Image unavailable"}
              </div>
            )}

            {/* Navigation arrows */}
            {hasPrev && (
              <button
                type="button"
                onClick={() => {
                  setSlideshowActive(false);
                  onNavigate(currentIndex - 1);
                }}
                className={`absolute left-0 top-1/2 -translate-y-1/2 ml-safe rounded-full p-5 min-h-[44px] min-w-[44px] ${OVER_PHOTO}`}
                aria-label="Previous"
              >
                <svg className="h-8 w-8" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
                </svg>
              </button>
            )}
            {hasNext && (
              <button
                type="button"
                onClick={() => {
                  setSlideshowActive(false);
                  onNavigate(currentIndex + 1);
                }}
                className={`absolute right-0 top-1/2 -translate-y-1/2 mr-safe rounded-full p-5 min-h-[44px] min-w-[44px] ${OVER_PHOTO}`}
                aria-label="Next"
              >
                <svg className="h-8 w-8" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
                </svg>
              </button>
            )}
          </div>

          {/* Keyboard hint overlay: not on a touch screen, which usually has no keys to
              press (an iPad with a keyboard and no trackpad does, and goes without them). */}
          <div
            className={`absolute bottom-12 inset-x-0 flex justify-center pointer-events-none touch:hidden transition-opacity duration-500 motion-reduce:transition-none ${
              showHints ? "opacity-100" : "opacity-0"
            }`}
            aria-hidden
          >
            <div className="flex flex-wrap justify-center gap-3 rounded-lg bg-black/60 px-4 py-2 text-xs text-gray-400 backdrop-blur-xs">
              <span><kbd className="font-mono">←/→</kbd> Navigate</span>
              <span><kbd className="font-mono">Esc</kbd> Close</span>
              <span><kbd className="font-mono">Shift+F</kbd> Fullscreen</span>
              <span><kbd className="font-mono">Space</kbd> Slideshow</span>
              {!isPublic && <span><kbd className="font-mono">d</kbd> Faces</span>}
              {onRatingChange && (
                <>
                  <span><kbd className="font-mono">f</kbd> Favorite</span>
                  <span><kbd className="font-mono">1-5</kbd> Stars</span>
                  <span><kbd className="font-mono">6-9</kbd> Colors</span>
                </>
              )}
              <span><kbd className="font-mono">?</kbd> Hints</span>
            </div>
          </div>
        </div>

        {/* Right: metadata panel — hidden in fullscreen */}
        {!isFullscreen && (
          <div
            className={`w-full border-t border-gray-700 bg-gray-900/50 p-4 lg:p-6 lg:w-80 lg:border-l lg:border-t-0 transition-[max-height] duration-200 motion-reduce:transition-none ${
              metaOpen
                ? "overflow-y-auto max-h-none"
                : "max-h-14 overflow-hidden"
            } lg:overflow-y-auto lg:max-h-none`}
          >
            {/* Details toggle — on a phone only, upright or sideways */}
            <button
              type="button"
              aria-expanded={metaOpen}
              className="flex w-full items-center justify-between md:hidden sideways:flex mb-4"
              onClick={() => setMetaOpen((o) => !o)}
            >
              <span className="text-sm font-medium text-gray-300">Details</span>
              <svg
                className={`h-4 w-4 text-gray-400 transition-transform motion-reduce:transition-none ${
                  metaOpen ? "" : "rotate-180"
                }`}
                viewBox="0 0 24 24"
                fill="none"
                aria-hidden
              >
                <path
                  d="M5 15l7-7 7 7"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>

            <div className="space-y-4">
              {/* Section 1: Basic info */}
              <div>
                <div className="text-lg font-medium text-gray-100">{filename}</div>
                <div className="mt-1 font-mono text-xs text-gray-500">
                  {(() => {
                    const parts = asset.rel_path.split("/");
                    const dirParts = parts.slice(0, -1);
                    if (!onPathClick || dirParts.length === 0) return asset.rel_path;
                    return (
                      <>
                        {dirParts.map((seg, i) => {
                          const path = dirParts.slice(0, i + 1).join("/");
                          return (
                            <span key={path}>
                              {i > 0 && <span className="text-gray-600">/</span>}
                              <button
                                type="button"
                                onClick={() => onPathClick(path, detail?.library_id ?? libraryId)}
                                className="text-gray-400 hover:text-indigo-300 hover:underline"
                              >
                                {seg}
                              </button>
                            </span>
                          );
                        })}
                        <span className="text-gray-600">/</span>
                        <span>{parts[parts.length - 1]}</span>
                      </>
                    );
                  })()}
                </div>
                <div className="mt-2 text-sm text-gray-400">
                  {/* Prefer the asset list-item file_size, but fall back
                      to the detail fetch when the list item is a
                      placeholder (file_size === 0). The cluster review
                      face drill-down constructs minimal AssetPageItems
                      with file_size: 0 because the cluster faces
                      endpoint only returns face_id + asset_id + rel_path
                      — the real bytes only come back via the detail
                      response, which now includes file_size. */}
                  {asset.file_size || detail?.file_size
                    ? `${formatFileSize(asset.file_size || detail?.file_size || 0)} · `
                    : null}
                  {detail?.media_type ?? asset.media_type}
                </div>
                {detail?.cut_off && (
                  <p className="mt-2 text-sm text-amber-300">
                    This file is incomplete: its end is missing. It may still open.{" "}
                    <a href={INCOMPLETE_HELP} target="_blank" rel="noopener noreferrer"
                      className="text-indigo-300 hover:text-indigo-200" aria-label="Help: incomplete files">
                      Help
                    </a>
                  </p>
                )}
                {found?.flagged && (
                  <section className="mt-2 rounded-md bg-gray-800/70 px-2 py-1.5 text-xs" aria-label="Found by">
                    <div className="font-medium uppercase tracking-wide text-gray-500">Found by</div>
                    <div className="mt-0.5 text-gray-300">
                      <span className="font-medium text-indigo-300">{found.label}</span>
                      {found.detail && <span className="text-gray-400">: “{found.detail}”</span>}
                    </div>
                  </section>
                )}
              </div>

              <hr className="border-gray-700" />

              {/* Section 2: description (a person's correction over the AI's) */}
              {detailFailed ? (
                <LoadFailed what="its details" error={detailFailed} onRetry={() => void loadDetail()} />
              ) : detailLoading && !detail ? (
                <div>
                  <div className="mb-1 text-xs font-medium uppercase tracking-wide text-gray-500">Description</div>
                  <MetadataSkeleton />
                </div>
              ) : (
                <CorrectableText
                  key={`${asset.asset_id}-description`}
                  label="Description"
                  value={detail?.ai_description}
                  corrected={corrected.includes("description")}
                  canEdit={canCorrect}
                  emptyText="No description yet"
                  saving={correct.isPending}
                  onSave={(value) => correct.mutateAsync({ assetId: asset.asset_id, body: { description: value } })}
                  onRemove={() => correct.mutateAsync({ assetId: asset.asset_id, body: { description: null } })}
                  render={(value) => <p className="italic text-gray-300">{value}</p>}
                />
              )}

              {/* Section: the text in an image */}
              {(detail?.ocr_text || corrected.includes("ocr_text") || (canCorrect && detail?.media_type === "image")) && (
                <>
                  <hr className="border-gray-700" />
                  <CorrectableText
                    key={asset.asset_id}
                    label="Text in Image"
                    value={detail?.ocr_text}
                    corrected={corrected.includes("ocr_text")}
                    canEdit={canCorrect}
                    emptyText="No text found"
                    saving={correct.isPending}
                    onSave={(value) => correct.mutateAsync({ assetId: asset.asset_id, body: { ocr_text: value } })}
                    onRemove={() => correct.mutateAsync({ assetId: asset.asset_id, body: { ocr_text: null } })}
                  />
                </>
              )}

              {/* Section 3: Tags */}
              {!detailFailed &&
                (detailLoading ||
                canCorrect ||
                (detail?.ai_tags && detail.ai_tags.length > 0)) && (
                <>
                  <hr className="border-gray-700" />
                  <div>
                    {detailLoading && !detail ? (
                      <MetadataSkeleton />
                    ) : (
                      <CorrectableTags
                        key={asset.asset_id}
                        tags={detail?.ai_tags ?? []}
                        corrected={corrected.includes("tags")}
                        canEdit={canCorrect}
                        saving={correct.isPending}
                        onSave={(tags) => correct.mutateAsync({ assetId: asset.asset_id, body: { tags } })}
                        onRemove={() => correct.mutateAsync({ assetId: asset.asset_id, body: { tags: null } })}
                        renderTag={(tag) =>
                          onTagClick ? (
                            <button
                              key={tag}
                              type="button"
                              onClick={() => onTagClick(tag)}
                              className="rounded-full bg-gray-700/60 px-2.5 py-0.5 text-xs text-gray-300 hover:bg-indigo-600/40 hover:text-indigo-200 transition-colors cursor-pointer"
                            >
                              {tag}
                            </button>
                          ) : (
                            <span
                              key={tag}
                              className="rounded-full bg-gray-700/60 px-2.5 py-0.5 text-xs text-gray-300"
                            >
                              {tag}
                            </span>
                          )
                        }
                      />
                    )}
                  </div>
                </>
              )}

              {/* Section: Transcript (video only; a visitor sees one only if there's one to show) */}
              {detail?.media_type === "video" && (!isPublic || !!detail.transcript_srt) && (
                <>
                  <hr className="border-gray-700" />
                  <div>
                    <div className="mb-1 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                      <span className="text-xs font-medium uppercase tracking-wide text-gray-500">
                        Transcript
                        {detail.transcript_language && (
                          <span className="ml-1 normal-case">({detail.transcript_language})</span>
                        )}
                      </span>
                      {detail.transcript_srt && (
                        <TranscriptActions
                          key={asset.asset_id}
                          assetId={asset.asset_id}
                          source={detail.transcript_source}
                          canEdit={canCorrect}
                          onChanged={() => queryClient.invalidateQueries({ queryKey: ["asset", asset.asset_id] })}
                          onRemoved={(was, byKeyboard) =>
                            setTranscriptRemoved({ was: { assetId: asset.asset_id, ...was }, takeFocus: byKeyboard })
                          }
                          onDownload={() => {
                            const blob = new Blob([detail.transcript_srt!], { type: "text/srt" });
                            const url = URL.createObjectURL(blob);
                            const a = document.createElement("a");
                            const stem = asset.rel_path.replace(/\.[^.]+$/, "").split("/").pop() || "transcript";
                            a.href = url;
                            a.download = `${stem}.srt`;
                            a.click();
                            URL.revokeObjectURL(url);
                          }}
                        />
                      )}
                    </div>
                    {detailLoading ? (
                      <MetadataSkeleton />
                    ) : detail?.transcript_srt ? (
                      <TranscriptViewer srt={detail.transcript_srt} onSeek={seekVideo} seekableUntil={playback.maxSeconds} />
                    ) : (
                      <NoTranscript
                        key={asset.asset_id}
                        assetId={asset.asset_id}
                        canEdit={canCorrect}
                        onChanged={() => queryClient.invalidateQueries({ queryKey: ["asset", asset.asset_id] })}
                      />
                    )}
                    {canCorrect && transcriptRemoved?.was.assetId === asset.asset_id && (
                      <Deleted
                        said="Removed."
                        className="mt-2"
                        takeFocus={transcriptRemoved.takeFocus}
                        onUndo={async () => {
                          const { srt, language } = transcriptRemoved.was;
                          await uploadTranscript(asset.asset_id, srt, language ?? undefined);
                          await queryClient.invalidateQueries({ queryKey: ["asset", asset.asset_id] });
                        }}
                        onDone={() => setTranscriptRemoved(null)}
                      />
                    )}
                  </div>
                </>
              )}

              {/* Section: People in a video: who's seen, when (a moment plays there), naming them (editors) */}
              {hasVideoFaces && (facesData?.faces.length ?? 0) > 0 && (
                <>
                  <hr className="border-gray-700" />
                  <div>
                    <div className="mb-1.5 text-xs font-medium uppercase tracking-wide text-gray-500">People</div>
                    <ul className="space-y-2" aria-label="People in this video">
                      {facesData!.faces.map((face) => {
                        const isDismissed = face.person?.dismissed === true;
                        const isNamed = face.person != null && !isDismissed;
                        const isPopoverTarget = assignFaceId === face.face_id;
                        return (
                          <li key={face.face_id} className="relative flex items-start gap-2">
                            <FaceCropImage faceId={face.face_id} size={36} />
                            <div className="min-w-0 flex-1 space-y-1">
                              {canCorrect ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setAssignFaceId(isPopoverTarget ? null : face.face_id);
                                    setAssignMode("pick");
                                    setNewPersonName("");
                                  }}
                                  className={`text-left text-sm ${isNamed ? "text-gray-100 hover:text-indigo-300" : "text-indigo-400 hover:text-indigo-300"}`}
                                >
                                  {isNamed ? face.person!.display_name : isDismissed ? "Not a person" : "Who is this?"}
                                </button>
                              ) : isNamed ? (
                                <button type="button" onClick={() => openPerson(face.person!.person_id)}
                                  className="text-left text-sm text-gray-100 hover:text-indigo-300">
                                  {face.person!.display_name}
                                </button>
                              ) : (
                                <span className="text-sm text-gray-500">Not named</span>
                              )}
                              <div className="flex flex-wrap gap-1">
                                {moments(face.seen_ms).map((m) => (
                                  <button
                                    key={m.start}
                                    type="button"
                                    disabled={!seekVideo}
                                    onClick={() => seekVideo?.(m.start / 1000)}
                                    title={seekVideo ? undefined : "Plays once the whole video is ready"}
                                    className="rounded-sm bg-gray-800 px-1.5 py-0.5 text-[11px] tabular-nums text-gray-300 hover:bg-indigo-600 hover:text-white disabled:opacity-50 disabled:hover:bg-gray-800"
                                  >
                                    {momentLabel(m)}
                                  </button>
                                ))}
                              </div>
                            </div>
                            {isPopoverTarget && (
                              <div
                                ref={faceBoxRef}
                                className="absolute left-0 top-full z-50 mt-1 w-64 max-h-[60vh] overflow-y-auto rounded-lg border border-gray-600 bg-gray-800 p-3 shadow-xl"
                                onClick={(e) => e.stopPropagation()}
                              >
                                {facePopoverBody(face, isNamed)}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                </>
              )}

              {/* Section: Rating */}
              {onRatingChange && (
                <>
                  <hr className="border-gray-700" />
                  <div className="space-y-2.5">
                    <div className="mb-1 text-xs font-medium uppercase tracking-wide text-gray-500">
                      Rating
                    </div>
                    <div className="flex items-center gap-3">
                      <HeartButton
                        favorite={rating?.favorite ?? false}
                        onClick={() => onRatingChange(asset.asset_id, { favorite: !(rating?.favorite ?? false) })}
                      />
                      <div className="h-4 w-px bg-gray-700" />
                      <StarPicker
                        stars={rating?.stars ?? 0}
                        onChange={(stars) => onRatingChange(asset.asset_id, { stars })}
                      />
                    </div>
                    <ColorPicker
                      color={rating?.color ?? null}
                      onChange={(color) => onRatingChange(asset.asset_id, { color })}
                    />
                  </div>
                </>
              )}

              {/* Section: Notes (a visitor sees one only if there's one to show) */}
              {!detailFailed && (!isPublic || !!detail?.note) && (
              <NoteSection
                key={`${asset.asset_id}-note`}
                readOnly={!canCorrect}
                asset={asset}
                note={detail?.note ?? null}
                noteAuthor={detail?.note_author ?? null}
                noteUpdatedAt={detail?.note_updated_at ?? null}
                loading={detailLoading}
                queryClient={queryClient}
              />
              )}

              {/* Section 4: Details */}
              <hr className="border-gray-700" />
              <div>
                <div className="mb-2 text-xs font-medium uppercase tracking-wide text-gray-500">
                  Details
                </div>
                {detailLoading ? (
                  <MetadataSkeleton />
                ) : (
                  <dl className="space-y-2">
                    {(detail?.taken_at || asset.file_mtime) && (
                      <div className="flex">
                        <dt className="w-2/5 text-xs text-gray-500">
                          {detail?.taken_at ? "Taken" : "File date"}
                        </dt>
                        <dd className="w-3/5 text-sm">
                          {onDateClick ? (
                            <button
                              type="button"
                              onClick={() =>
                                onDateClick(
                                  (detail?.taken_at ?? asset.file_mtime)!.slice(0, 10),
                                )
                              }
                              title="Filter to this date"
                              className="text-gray-300 hover:text-indigo-400 hover:underline transition-colors text-left"
                            >
                              {formatTakenAt(detail?.taken_at ?? asset.file_mtime)}
                            </button>
                          ) : (
                            <span className="text-gray-300">
                              {formatTakenAt(detail?.taken_at ?? asset.file_mtime)}
                            </span>
                          )}
                        </dd>
                      </div>
                    )}
                    {detail &&
                      (detail.camera_make || detail.camera_model) && (
                        <div className="flex">
                          <dt className="w-2/5 text-xs text-gray-500">Camera</dt>
                          <dd className="w-3/5 text-sm">
                            <FilterLink
                              filters={{
                                ...(detail.camera_make
                                  ? { camera_make: detail.camera_make }
                                  : {}),
                                ...(detail.camera_model
                                  ? { camera_model: detail.camera_model }
                                  : {}),
                              }}
                              onFilterClick={onFilterClick}
                              title="Filter by this camera"
                            >
                              {[detail.camera_make, detail.camera_model]
                                .filter(Boolean)
                                .join(" ")}
                            </FilterLink>
                          </dd>
                        </div>
                      )}
                    {detail && detail.lens_model && (
                      <div className="flex">
                        <dt className="w-2/5 text-xs text-gray-500">Lens</dt>
                        <dd className="w-3/5 text-sm">
                          <FilterLink
                            filters={{ lens: detail.lens_model }}
                            onFilterClick={onFilterClick}
                            title="Filter by this lens"
                          >
                            {detail.lens_model}
                          </FilterLink>
                        </dd>
                      </div>
                    )}
                    {detail && (
                      <div className="flex">
                        <dt className="w-2/5 text-xs text-gray-500">Exposure</dt>
                        <dd className="w-3/5 text-sm">
                          {detail.exposure_time_us != null ||
                          detail.aperture != null ||
                          detail.iso != null ? (
                            <span className="flex flex-wrap items-center gap-x-1.5">
                              {onFilterClick ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    const filters: Record<string, string> = {};
                                    if (detail.exposure_time_us != null) filters.exposure = String(detail.exposure_time_us);
                                    if (detail.iso != null) filters.iso = String(detail.iso);
                                    if (detail.aperture != null) filters.aperture = String(detail.aperture);
                                    onFilterClick(filters);
                                  }}
                                  title="Filter by all exposure settings"
                                  className="text-gray-500 hover:text-indigo-400 transition-colors text-xs mr-0.5"
                                >
                                  ▸
                                </button>
                              ) : null}
                              {detail.exposure_time_us != null && (
                                <FilterLink
                                  filters={{ exposure: String(detail.exposure_time_us) }}
                                  onFilterClick={onFilterClick}
                                  title="Filter by this shutter speed"
                                >
                                  {formatExposure(detail.exposure_time_us)}
                                </FilterLink>
                              )}
                              {detail.aperture != null && (
                                <FilterLink
                                  filters={{ aperture: String(detail.aperture) }}
                                  onFilterClick={onFilterClick}
                                  title="Filter by this aperture"
                                >
                                  f/{detail.aperture}
                                </FilterLink>
                              )}
                              {detail.iso != null && (
                                <FilterLink
                                  filters={{ iso: String(detail.iso) }}
                                  onFilterClick={onFilterClick}
                                  title="Filter by this ISO"
                                >
                                  ISO {detail.iso}
                                </FilterLink>
                              )}
                            </span>
                          ) : (
                            <FilterLink
                              filters={{ has_exposure: "no" }}
                              onFilterClick={onFilterClick}
                              title="Find images with no exposure data"
                            >
                              Unknown
                            </FilterLink>
                          )}
                        </dd>
                      </div>
                    )}
                    {detail &&
                      detail.focal_length != null && (
                        <div className="flex">
                          <dt className="w-2/5 text-xs text-gray-500">
                            Focal length
                          </dt>
                          <dd className="w-3/5 text-sm">
                            <FilterLink
                              filters={{ focal_length: String(detail.focal_length) }}
                              onFilterClick={onFilterClick}
                              title="Filter by this focal length"
                            >
                              {detail.focal_length}mm
                              {detail.focal_length_35mm != null &&
                                detail.focal_length_35mm !== detail.focal_length &&
                                ` (${detail.focal_length_35mm}mm eq.)`}
                            </FilterLink>
                          </dd>
                        </div>
                      )}
                    {detail && detail.flash_fired != null && (
                      <div className="flex">
                        <dt className="w-2/5 text-xs text-gray-500">Flash</dt>
                        <dd className="w-3/5 text-sm text-gray-300">
                          {detail.flash_fired ? "Fired" : "No flash"}
                        </dd>
                      </div>
                    )}
                    {detail &&
                      detail.width != null &&
                      detail.height != null && (
                        <div className="flex">
                          <dt className="w-2/5 text-xs text-gray-500">
                            Dimensions
                          </dt>
                          <dd className="w-3/5 text-sm text-gray-300">
                            {detail.width} × {detail.height}
                          </dd>
                        </div>
                      )}
                    {detail && (
                      <LocationRow
                        gpsLat={detail.gps_lat}
                        gpsLon={detail.gps_lon}
                        location={detail.location}
                        canEdit={canCorrect}
                        busy={locationBusy}
                        error={locationError}
                        onNearbyClick={onNearbyClick}
                        onClear={() => changeLocation(() => clearLocations([asset.asset_id]))}
                        onAccept={() => changeLocation(() => acceptLocations([asset.asset_id]))}
                      />
                    )}
                    {(asset.file_size || detail?.file_size) ? (
                      <div className="flex">
                        <dt className="w-2/5 text-xs text-gray-500">File size</dt>
                        <dd className="w-3/5 text-sm text-gray-300">
                          {formatFileSize(asset.file_size || detail?.file_size || 0)}
                        </dd>
                      </div>
                    ) : null}
                    {(detail?.content_hash || asset.content_hash) && (
                      <div className="flex">
                        <dt className="w-2/5 text-xs text-gray-500">Content hash</dt>
                        <dd
                          className="w-3/5 font-mono text-xs text-gray-400"
                          title={
                            (detail?.content_hash || asset.content_hash) ?? undefined
                          }
                        >
                          {(detail?.content_hash || asset.content_hash)?.slice(0, 20)}…
                        </dd>
                      </div>
                    )}
                  </dl>
                )}
              </div>

              {detail?.facts && detail.facts.length > 0 && <PluginFactsSection plugins={detail.facts} />}

              {onAddToProject && (
                <>
                  <hr className="border-gray-700" />
                  <button
                    type="button"
                    onClick={() => onAddToProject(asset.asset_id)}
                    className="w-full rounded-lg border border-gray-700 bg-gray-800/50 px-3 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700 hover:text-gray-100"
                  >
                    Add to project
                  </button>
                </>
              )}

              {mayLink && (
                <>
                  {!onAddToProject && <hr className="border-gray-700" />}
                  <button
                    type="button"
                    onClick={() => setLinking(true)}
                    className="w-full rounded-lg border border-gray-700 bg-gray-800/50 px-3 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700 hover:text-gray-100"
                  >
                    Link to this {isVideo ? "video" : "photo"}
                  </button>
                </>
              )}

              {isPublic && detail?.can_report && (
                <>
                  <hr className="border-gray-700" />
                  <button type="button" onClick={() => setReporting(true)} className="text-sm text-gray-400 hover:text-gray-200">
                    Report this {isVideo ? "video" : "photo"}
                  </button>
                </>
              )}

              {canCorrect && (onArchive || onTrash) && (
                <>
                  <hr className="border-gray-700" />
                  <div className="flex gap-2">
                    {onArchive && (
                      <button
                        type="button"
                        onClick={() => onArchive(asset.asset_id)}
                        title="Out of sight, kept forever with everything it has"
                        className="flex-1 rounded-lg border border-gray-700 bg-gray-800/50 px-3 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700 hover:text-gray-100"
                      >
                        Archive
                      </button>
                    )}
                    {onTrash && (
                      <button
                        type="button"
                        onClick={() => onTrash(asset.asset_id)}
                        className="flex-1 rounded-lg border border-red-900/60 bg-red-950/20 px-3 py-2 text-sm text-red-300 transition-colors hover:bg-red-900/40 hover:text-red-200"
                      >
                        Move to trash
                      </button>
                    )}
                  </div>
                </>
              )}

              {hasFaces && (
                <>
                  <hr className="border-gray-700" />
                  <button
                    type="button"
                    onClick={() => setShowFaces(!showFaces)}
                    className="w-full rounded-lg border border-gray-700 bg-gray-800/50 px-3 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700 hover:text-gray-100"
                  >
                    {showFaces ? "Hide faces" : "Show faces"}
                  </button>
                </>
              )}

              {offersSimilar && (
                <>
                  <hr className="border-gray-700" />
                  <button
                    type="button"
                    onClick={() => setShowSimilar((s) => !s)}
                    className="w-full rounded-lg border border-gray-700 bg-gray-800/50 px-3 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700 hover:text-gray-100"
                  >
                    {showSimilar ? "Hide similar" : "Find similar"}
                  </button>
                  {showSimilar && (
                    <div className="space-y-2">
                      {!isPublic && (
                        <p className="text-xs text-gray-500">
                          {similarIn ? "In this library" : "In all your libraries"}
                        </p>
                      )}
                      {similarLoading && (
                        <div className="grid grid-cols-2 gap-2">
                          {[1, 2, 3, 4].map((i) => (
                            <div
                              key={i}
                              className="aspect-square animate-pulse rounded-lg bg-gray-700"
                            />
                          ))}
                        </div>
                      )}
                      {similarFailed && (
                        <p role="alert" className="text-xs text-red-400">Couldn't look for similar clips. Try again.</p>
                      )}
                      {similarData &&
                        !similarData.embedding_available && (
                          <p className="text-xs text-gray-500">
                            {isVideo
                              ? "Its scenes aren't compared by their look yet."
                              : "No visual embedding yet for this image."}
                          </p>
                        )}
                      {!similarLoading &&
                        similarData?.embedding_available &&
                        similarData.hits.length === 0 && (
                          <p className="text-xs text-gray-500">
                            Nothing found that looks like it.
                          </p>
                        )}
                      {!similarLoading &&
                        similarData?.embedding_available &&
                        similarData.hits.length > 0 && (
                          <div className="grid grid-cols-2 gap-2">
                            {similarData.hits.map((hit) => (
                              <SimilarThumbnail
                                key={hit.asset_id}
                                hit={hit}
                                isPublic={isPublic}
                                publicLibraryId={publicLibraryId ?? libraryId}
                                onClick={() => {
                                  if (onSimilarClick) {
                                    onSimilarClick({
                                      asset_id: hit.asset_id,
                                      rel_path: hit.rel_path,
                                      file_size: hit.file_size ?? 0,
                                      file_mtime: null,
                                      content_hash: null,
                                      media_type:
                                        hit.media_type ?? "image/jpeg",
                                      width: hit.width ?? null,
                                      height: hit.height ?? null,
                                      taken_at: null,
                                      status: "indexed",
                                      duration_sec: null,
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
                                    }, hit.at_ms != null ? hit.at_ms / 1000 : undefined);
                                  }
                                }}
                              />
                            ))}
                          </div>
                        )}
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        )}
      </div>
      {linking && (
        <LinkModal what={isVideo ? "video" : "photo"} target={{ asset_id: asset.asset_id }} onClose={() => setLinking(false)} />
      )}
      {reporting && (
        <ReportModal what={isVideo ? "video" : "photo"} assetId={asset.asset_id} page={{ publicLibraryId, publicProjectId }}
          onClose={() => setReporting(false)} />
      )}
    </div>
  );
}
