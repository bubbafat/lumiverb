export function basename(relPath: string): string {
  const i = relPath.lastIndexOf("/");
  return i >= 0 ? relPath.slice(i + 1) : relPath;
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Format exposure time from microseconds to display string (e.g. 4000 → "1/250"). */
export function formatExposure(us: number | null): string | null {
  if (us == null || us <= 0) return null;
  const secs = us / 1_000_000;
  if (secs >= 1) return secs === Math.floor(secs) ? `${secs}s` : `${secs.toFixed(1)}s`;
  const denom = Math.round(1 / secs);
  return `1/${denom}`;
}

export function formatDate(iso: string | null): string {
  if (!iso) return "Unknown";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return "Unknown";
  }
}

/** When a clip was taken, as its file says: the camera's own clock, the same for everyone who looks, wherever
 * they are. The server keeps that clock as if it were UTC (ADR-017), so it's read back as UTC. */
export function formatTakenAt(iso: string | null | undefined): string {
  const taken = iso ? new Date(iso) : null;
  return taken && !Number.isNaN(taken.getTime()) ? taken.toLocaleString(undefined, { timeZone: "UTC" }) : "Unknown";
}

/** The days these of the clips were taken, from the first to the last, as a person says them: "Dec 19, 2026",
 * "Dec 19 – 21, 2026". "" when none has a date. The camera's own days, as formatTakenAt. */
export function daysTaken(clips: { asset_id: string; taken_at?: string | null }[], assetIds: string[]): string {
  const these = new Set(assetIds);
  let first = Infinity;
  let last = -Infinity;
  for (const clip of clips) {
    if (!clip.taken_at || !these.has(clip.asset_id)) continue;
    const time = new Date(clip.taken_at).getTime();
    if (Number.isNaN(time)) continue;
    first = Math.min(first, time);
    last = Math.max(last, time);
  }
  if (first > last) return "";
  const days = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  // Plain spaces: these name a project, which is looked for by typing.
  return days.formatRange(first, last).replace(/\s/g, " ");
}

/** "5 photos", "1 video", "3 of 10 items": what a list holds, by the media filter in force. "100+ photos" when there are
 * more to load and nothing says how many. */
export function mediaCount(n: number, media?: string | null, ofTotal?: number | null, more = false): string {
  const noun = media === "image" ? "photo" : media === "video" ? "video" : "item";
  const of = ofTotal != null ? ` of ${ofTotal.toLocaleString()}` : more ? "+" : "";
  return `${n.toLocaleString()}${of} ${noun}${n === 1 && of === "" ? "" : "s"}`;
}

/** When something in the trash is deleted for good: `days` after it went in.
 * Null when the trash is emptied by hand only (days null) or the time is unknown. */
export function deletedForGoodOn(trashedAt: string | null | undefined, days: number | null | undefined): Date | null {
  if (!trashedAt || days == null) return null;
  const t = new Date(trashedAt).getTime();
  return Number.isNaN(t) ? null : new Date(t + days * 86_400_000);
}

/** "Oct 31", or "Oct 31, 2027" outside this year. */
export function shortDate(d: Date): string {
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) });
}

/** "40 seconds ago", "1 minute ago", "2 hours ago", "3 days ago": the server's `ago()` wording. */
export function timeAgo(iso: string, now: number = Date.now()): string {
  const seconds = Math.max(0, Math.floor((now - new Date(iso).getTime()) / 1000));
  for (const [unit, size, least] of [["day", 86400, 2], ["hour", 3600, 1], ["minute", 60, 1]] as const) {
    if (seconds >= size * least) {
      const n = Math.round(seconds / size);
      return `${n} ${unit}${n === 1 ? "" : "s"} ago`;
    }
  }
  return `${seconds} second${seconds === 1 ? "" : "s"} ago`;
}

/** When a pause ends by itself, in this browser's own time zone: "9:40 PM" today, "Tue 9:40 AM" within the week,
 * "Mon, Dec 28, 9:40 AM" past it. Unlike when a clip was taken (formatTakenAt), it's when this person's server gets
 * back to work, so it's told by their clock (Robert, Dec 21: "I need you to pause for 2 hours"). */
export function pauseEnds(iso: string, now: Date = new Date()): string {
  const end = new Date(iso);
  if (Number.isNaN(end.getTime())) return "";
  const time = end.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  if (end.toDateString() === now.toDateString()) return time;
  const days = (end.getTime() - now.getTime()) / 86_400_000;
  const day = days > 0 && days < 6
    ? end.toLocaleDateString(undefined, { weekday: "short" })
    : end.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }) + ",";
  return `${day} ${time}`;
}

/** A span of time, roughly: "under a minute", "4 min", "2 h 5 min", "13 h", "2 days 3 h". */
export function duration(seconds: number): string {
  if (seconds < 60) return "under a minute";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 10) return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
  if (hours < 48) return `${Math.round(minutes / 60)} h`;
  const days = Math.floor(hours / 24);
  if (days > 30) return "over a month";
  return hours % 24 ? `${days} days ${hours % 24} h` : `${days} days`;
}

/** "about 2 h 5 min", or "under a minute" (no "about" in front of that). */
export function about(seconds: number): string {
  const span = duration(seconds);
  return seconds < 60 || span === "over a month" ? span : `about ${span}`;
}
