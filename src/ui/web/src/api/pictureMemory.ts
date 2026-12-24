import { PREVIEW, THUMBNAIL } from "../lib/names";

/**
 * Pictures this tab has shown, kept in its memory, so scrolling back up a grid or going back to a photo shows them at
 * once, with no request. Only thumbnails and previews (a video's poster is its preview): a video's preview is large
 * and made per playback cap, and face crops have the browser's own cache.
 *
 * Each kind has its own budget, so paging through large previews doesn't push the grid's thumbnails out. The least
 * recently shown goes first, and a picture shown again goes to the back of the line. Nothing is kept past the page:
 * it's emptied when the person changes (forgetPictures), and a reload or another tab's sign-in or sign-out (which
 * reloads this one) starts it afresh.
 *
 * A cell makes its own object URL from a kept picture and revokes it when it goes. Dropping a picture from here
 * revokes nothing: a cell still showing it keeps it alive.
 */

type KeptName = typeof THUMBNAIL | typeof PREVIEW;

const MB = 1024 * 1024;

/** How much of each kind is kept, in bytes. */
export const BUDGET: Readonly<Record<KeptName, number>> = { [THUMBNAIL]: 24 * MB, [PREVIEW]: 16 * MB };

/** Nothing larger is kept. */
export const LARGEST = 4 * MB;

/** Map order is the order last shown: the first is the next to go. */
const kept: Record<KeptName, Map<string, Blob>> = { [THUMBNAIL]: new Map(), [PREVIEW]: new Map() };
const used: Record<KeptName, number> = { [THUMBNAIL]: 0, [PREVIEW]: 0 };

/** Counts each emptying, so a download asked for before one isn't kept after it. */
let era = 0;

function isKeptName(name: string): name is KeptName {
  return name === THUMBNAIL || name === PREVIEW;
}

/** Where a picture is asked for from: signed in, or a public page by the project or library it shares. */
export type PictureScope = "signed-in" | { publicProjectId?: string; publicLibraryId?: string };

/** What a picture is kept under; null for a kind that isn't kept. A public page's and a signed-in page's pictures
 * are apart, as their access is. */
export function pictureKey(assetId: string, name: string, scope: PictureScope): string | null {
  if (!assetId || !isKeptName(name)) return null;
  const from = scope === "signed-in" ? ["signed-in"] : ["public", scope.publicProjectId ?? "", scope.publicLibraryId ?? ""];
  return JSON.stringify([...from, name, assetId]);
}

function nameOf(key: string): KeptName {
  const parts = JSON.parse(key) as string[];
  return parts[parts.length - 2] as KeptName;
}

/** Whether a picture is kept, without counting it as shown. */
export function isPictureKept(key: string | null): boolean {
  return key !== null && kept[nameOf(key)].has(key);
}

/** A kept picture, now the most recently shown; undefined when it isn't kept. */
export function keptPicture(key: string | null): Blob | undefined {
  if (key === null) return undefined;
  const shelf = kept[nameOf(key)];
  const blob = shelf.get(key);
  if (blob) {
    shelf.delete(key);
    shelf.set(key, blob);
  }
  return blob;
}

/** The current era, read when a download is asked for and given back to keepPicture. */
export function pictureEra(): number {
  return era;
}

/** Keeps a picture that loaded: only an image, whole and not empty, no larger than LARGEST, asked for since the last
 * emptying.
 * Then the least recently shown go until the kind is within its budget. */
export function keepPicture(key: string | null, blob: Blob, askedIn: number): void {
  if (key === null || askedIn !== era || !blob.type.startsWith("image/") || blob.size === 0 || blob.size > LARGEST) {
    return;
  }
  const name = nameOf(key);
  const shelf = kept[name];
  const before = shelf.get(key);
  if (before) {
    shelf.delete(key);
    used[name] -= before.size;
  }
  shelf.set(key, blob);
  used[name] += blob.size;
  for (const [oldest, old] of shelf) {
    if (used[name] <= BUDGET[name]) break;
    shelf.delete(oldest);
    used[name] -= old.size;
  }
}

/** Lets every kept picture go: the person changed (a sign-in, a sign-out). Downloads still on their way aren't kept. */
export function forgetPictures(): void {
  for (const name of [THUMBNAIL, PREVIEW] as const) {
    kept[name].clear();
    used[name] = 0;
  }
  era += 1;
}

/** Bytes kept of each kind (tests). */
export function keptBytes(): Readonly<Record<KeptName, number>> {
  return { ...used };
}
