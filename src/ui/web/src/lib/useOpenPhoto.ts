import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { queryOptions, useQuery } from "@tanstack/react-query";
import { useLocation, useNavigate, type SetURLSearchParams } from "react-router-dom";
import { ApiError, getAsset } from "../api/client";
import type { AssetPageItem } from "../api/types";
import { clipToOpen } from "./clipToOpen";

/** The address's own word for the open photo: `?asset=<id>`. Never part of a search (withoutPhoto). */
const PARAM = "asset";
/** Safari refuses more than about 100 address changes in 10 seconds: a held arrow key writes one this often. */
const WRITE_EVERY_MS = 300;

/** How a page writes the address when a click in the viewer leaves it (a tag, a date): over the photo's own entry, so
 * Back goes to the grid as it was before the photo. Call `leave` in the same click. */
export const LEAVING = { replace: true } as const;

/** Whether this Back entry is a photo opened from the page behind it (the mark `open` leaves), not a link to one. */
export function photoOpenedHere(state: unknown): boolean {
  return typeof state === "object" && state !== null && (state as { openedHere?: unknown }).openedHere === true;
}

/** An address's search, without the photo open on it. */
export function withoutPhoto(params: URLSearchParams): string {
  const rest = new URLSearchParams(params);
  rest.delete(PARAM);
  return rest.toString();
}

const answered = (error: unknown, ...statuses: number[]) => error instanceof ApiError && statuses.includes(error.status);

interface Through {
  /** A visitor's page: it asks as one, through the page's library or project. */
  isPublic?: boolean;
  publicLibraryId?: string;
  publicProjectId?: string;
}

/** One photo's details. The viewer and the page behind it ask with this, so it's one request for both. */
export function photoDetail(assetId: string, { isPublic, publicLibraryId, publicProjectId }: Through) {
  return queryOptions({
    queryKey: ["asset", assetId, publicLibraryId ?? null, publicProjectId ?? null],
    queryFn: () => getAsset(assetId, isPublic ? publicLibraryId : undefined, isPublic ? publicProjectId : undefined),
    // "No" stays no; anything else is asked once more.
    retry: (failures, error) => failures < 1 && !answered(error, 401, 403, 404),
  });
}

interface OpenPhotoOptions extends Through {
  /** The page's address, written one change a click (useSearchParamsBatched). */
  address: [URLSearchParams, SetURLSearchParams];
  /** What the viewer steps through, in the grid's order, and whether there's more to load. */
  photos: AssetPageItem[];
  hasMore: boolean;
  /** The grid, whose tiles say which photo they are (data-asset-id): focus goes back there. */
  gridEl: HTMLElement | null;
  /** Opened from a search's best matches: of a photo's two tiles, the first. */
  fromBest?: boolean;
  /** Whether the page knows yet who's looking (a public page asks its library first). */
  ready?: boolean;
  /** Tells the person why a photo didn't open. */
  say: (text: string) => void;
}

/**
 * The open photo, kept in the page's address: a phone's back swipe closes it, a reload keeps it, and its link can be
 * sent. The address alone decides whether the viewer is open, so whatever closes it changes the address:
 *
 * - Opening adds a Back entry, marked as opened from here. Stepping to another photo replaces it, so one Back always
 *   closes the viewer.
 * - × and Escape, and archiving or trashing it, go Back over that entry. A photo opened by its link has no page
 *   behind it: they stay on this one.
 * - Leaving by a click that narrows the page (a tag, a date) replaces the entry (LEAVING).
 * - A photo whose file was changed or replaced is a new one: the address goes on to what's at its path now.
 */
export function useOpenPhoto({
  address: [searchParams, setSearchParams], photos, hasMore, gridEl, fromBest = false, ready = true, say, ...through
}: OpenPhotoOptions) {
  const navigate = useNavigate();
  const { state } = useLocation();
  const inAddress = searchParams.get(PARAM) || null;

  // Stepped to: shown at once, while the address follows.
  const [stepped, setStepped] = useState<AssetPageItem | null>(null);
  const id = inAddress === null ? null : (stepped?.asset_id ?? inAddress);

  const detail = useQuery({ ...photoDetail(id ?? "", through), enabled: id !== null && ready });
  const index = useMemo(() => (id === null ? -1 : photos.findIndex((p) => p.asset_id === id)), [photos, id]);
  // The last one shown, for a photo a refresh takes out of the list while it's open.
  const kept = useRef<AssetPageItem | null>(null);
  const fetched = useMemo(() => (detail.data ? { ...clipToOpen(detail.data), face_count: detail.data.face_count } : null), [detail.data]);
  let photo: AssetPageItem | null = null;
  if (id !== null) photo = stepped ?? photos[index] ?? (kept.current?.asset_id === id ? kept.current : fetched);
  kept.current = photo;

  const latest = useRef({ id, state, navigate, setSearchParams });
  latest.current = { id, state, navigate, setSearchParams };
  // What was last asked for, before the address says so: a second click or a held Escape does nothing more.
  const wanted = useRef(inAddress);
  const waiting = useRef<{ id: string; timer: number } | null>(null);
  const writtenAt = useRef(0);

  const stopWaiting = useCallback(() => {
    if (waiting.current) window.clearTimeout(waiting.current.timer);
    waiting.current = null;
  }, []);

  useEffect(() => {
    wanted.current = inAddress;
    if (inAddress === null) stopWaiting();
    setStepped((s) => (s === null || inAddress === null || s.asset_id === inAddress ? null : s));
  }, [inAddress, stopWaiting]);
  useEffect(() => stopWaiting, [stopWaiting]);

  const write = useCallback((next: string | null, how: { replace?: boolean; state?: unknown }) => {
    latest.current.setSearchParams((prev) => {
      if (next === null) prev.delete(PARAM);
      else prev.set(PARAM, next);
      return prev;
    }, how);
  }, []);

  const open = useCallback((asset: AssetPageItem) => {
    if (wanted.current === asset.asset_id) return;
    wanted.current = asset.asset_id;
    write(asset.asset_id, { state: { openedHere: true } });
  }, [write]);

  /** Shows another photo in the open viewer. */
  const step = useCallback((asset: AssetPageItem) => {
    if (latest.current.id === asset.asset_id) return;
    setStepped(asset);
    if (waiting.current) {
      waiting.current.id = asset.asset_id;
      return;
    }
    const follow = (to: string) => {
      writtenAt.current = Date.now();
      write(to, { replace: true, state: latest.current.state });
    };
    const wait = writtenAt.current + WRITE_EVERY_MS - Date.now();
    if (wait <= 0) {
      follow(asset.asset_id);
      return;
    }
    const from = window.location.href;
    const timer = window.setTimeout(() => {
      const to = waiting.current?.id;
      waiting.current = null;
      // Gone elsewhere meanwhile (a swipe back): writing now would open the photo again there.
      if (to !== undefined && window.location.href === from) follow(to);
      else setStepped(null);
    }, wait);
    waiting.current = { id: asset.asset_id, timer };
  }, [write]);

  /** Out of the viewer by a click that narrows the page: see LEAVING. */
  const leave = useCallback(() => {
    stopWaiting();
    wanted.current = null;
    write(null, LEAVING);
  }, [stopWaiting, write]);

  /** ×, Escape, and a photo that's no longer here. */
  const close = useCallback(() => {
    if (wanted.current === null) return;
    if (photoOpenedHere(latest.current.state)) {
      stopWaiting();
      wanted.current = null;
      latest.current.navigate(-1);
    } else {
      leave();
    }
  }, [leave, stopWaiting]);

  // The server's no, to a link or to the open viewer's next look: the same words whether it's gone or not theirs to
  // see, so they don't say which.
  const failed = id !== null && !detail.isFetching ? detail.error : null;
  const now = failed instanceof ApiError && failed.code === "replaced" ? failed.details?.asset_id : undefined;
  const replacedBy = typeof now === "string" ? now : null;
  const gone = replacedBy === null && answered(failed, 403, 404);
  const unopened = failed !== null && replacedBy === null && !gone && photo === null ? failed.message : null;
  useEffect(() => {
    if (replacedBy !== null) {
      stopWaiting();
      wanted.current = replacedBy;
      setStepped(null);
      write(replacedBy, { replace: true, state: latest.current.state });
    } else if (gone) {
      say("That photo isn't available.");
      close();
    } else if (unopened !== null) {
      // Its address stays: a reload, or the network coming back, tries again.
      say(`Couldn't open the photo: ${unopened}`);
    }
  }, [id, replacedBy, gone, unopened, say, close, stopWaiting, write]);

  // Closed, however it was: focus goes to the photo's tile, for the keyboard and VoiceOver to carry on from. The grid
  // keeps only the rows near the screen, so it may be the one first opened, or the grid itself.
  const seen = useRef<{ first: string; last: string } | null>(null);
  const shown = photo !== null;
  useEffect(() => {
    if (id !== null) {
      if (shown) seen.current = { first: seen.current?.first ?? id, last: id };
      return;
    }
    if (seen.current === null) return;
    const { first, last } = seen.current;
    seen.current = null;
    const tiles = Array.from(gridEl?.querySelectorAll<HTMLElement>("[data-asset-id]") ?? []);
    const tileOf = (wantedId: string) => {
      const its = tiles.filter((t) => t.dataset.assetId === wantedId);
      return its[fromBest ? 0 : its.length - 1];
    };
    (tileOf(last) ?? tileOf(first) ?? gridEl)?.focus({ preventScroll: true });
  }, [id, shown, gridEl, fromBest]);

  // Not in what's loaded (a link, a similar photo): shown alone until it is.
  const listed = index >= 0;
  const alone = useMemo(() => (photo && !listed ? [photo] : null), [photo, listed]);
  return { photo, photos: alone ?? photos, hasMore: listed && hasMore, open, step, close, leave };
}
