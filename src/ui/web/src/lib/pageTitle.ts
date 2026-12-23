import { useEffect } from "react";

/**
 * The tab's title: what's open, then the page, then "Lumiverb" ("12 Jun 2024 · Holidays · Lumiverb"). It's what
 * history, bookmarks, the tab list and a shared screen show, so nothing in it that a photo's details would hide:
 * never a file name or a place. One place writes it, so a translation later changes one place.
 */
const BRAND = "Lumiverb";
let page: readonly string[] = [];
let photo: { label: string } | null = null;

function write(): void {
  document.title = [photo?.label, ...page, BRAND].filter(Boolean).join(" · ");
}

/** This page's names, most specific first. A name not loaded yet is left out until it is. */
export function usePageTitle(...names: (string | null | undefined)[]): void {
  const key = JSON.stringify(names.filter((name): name is string => !!name && name.trim() !== ""));
  useEffect(() => {
    const mine: readonly string[] = JSON.parse(key);
    page = mine;
    write();
    return () => {
      // The page after this one may already have set its own.
      if (page === mine) {
        page = [];
        write();
      }
    };
  }, [key]);
}

/** While a photo is open, it goes first. */
export function usePhotoTitle(label: string): void {
  useEffect(() => {
    const mine = { label };
    photo = mine;
    write();
    return () => {
      // Another viewer may have opened since.
      if (photo === mine) {
        photo = null;
        write();
      }
    };
  }, [label]);
}

/**
 * An open photo's part of the title: the day it was taken ("12 Jun 2024", in this browser's own way of writing a
 * date), read as the camera's clock (formatTakenAt), or "Photo" or "Video" without one.
 */
export function photoTitle(takenAt: string | null | undefined, mediaType: string): string {
  const taken = takenAt ? new Date(takenAt) : null;
  if (taken && !Number.isNaN(taken.getTime())) {
    return taken.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  }
  return mediaType === "video" || mediaType.startsWith("video/") ? "Video" : "Photo";
}
