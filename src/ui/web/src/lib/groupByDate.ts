import type { AssetPageItem } from "../api/types";

export interface DateGroup {
  label: string; // e.g. "Tuesday, June 4, 2024" or "Unknown date"; "" for a sort that isn't by a date
  dateIso: string | null; // YYYY-MM-DD of a taken date (its header filters by it), else null
  assets: AssetPageItem[]; // ordered assets in this group
}

/** The date a clip is grouped under for a sort by date: its taken date (else its file's), when it was added, or
 * when it last changed. None for a sort that isn't by a date. */
const DATE_OF: Record<string, (asset: AssetPageItem) => string | null | undefined> = {
  taken_at: (asset) => asset.taken_at ?? asset.file_mtime,
  created_at: (asset) => asset.created_at,
  changed_at: (asset) => asset.changed_at,
};

/** The clips under a header for each day.
 *
 * sortedBy: what the server sorted them by (a browse page's sort). They're grouped by that date, in the order
 * they came (ascending or descending, as asked), or kept as one group with no header's words for a sort that
 * isn't by a date (size, name). Without it (a project's own order), by taken date, newest day first.
 *
 * A taken date's day is the camera's own (formatTakenAt), the same for everyone and the day its header filters
 * by. When a clip was added or changed is a moment here, so its day is the viewer's. */
export function groupAssetsByDate(assets: AssetPageItem[], sortedBy?: string): DateGroup[] {
  if (!assets.length) return [];
  const sort = sortedBy ?? "taken_at";
  const dateOf = DATE_OF[sort];
  const timeZone = sort === "taken_at" ? "UTC" : undefined;
  if (!dateOf) return [{ label: "", dateIso: null, assets }];

  // One formatter for the call, and each day's words worked out once: a formatter of its own for every clip took
  // seconds at 100,000 clips, and the grid groups them all again as each page comes. Made here, not kept between
  // calls, so it's in the viewer's zone as it is now, as the day keys below are.
  const format = new Intl.DateTimeFormat("en-US", { weekday: "long", year: "numeric", month: "long", day: "numeric", timeZone });
  const labelOfDay = new Map<string, string>();
  type Group = DateGroup & { latest: number | null };
  const groupsByLabel = new Map<string, Group>();
  for (const asset of assets) {
    const dateStr = dateOf(asset);
    const d = dateStr ? new Date(dateStr) : null;
    const time = d !== null && !Number.isNaN(d.getTime()) ? d.getTime() : null;
    let label = "Unknown date";
    if (time !== null) {
      // The day in the zone it's labelled in: the camera's (UTC) or the viewer's.
      const day = timeZone === "UTC"
        ? `${d!.getUTCFullYear()}-${d!.getUTCMonth()}-${d!.getUTCDate()}`
        : `${d!.getFullYear()}-${d!.getMonth()}-${d!.getDate()}`;
      const known = labelOfDay.get(day);
      if (known !== undefined) label = known;
      else labelOfDay.set(day, (label = format.format(d!)));
    }
    let group = groupsByLabel.get(label);
    if (!group) {
      // Only a taken date's header filters by its day (date_from / date_to are taken dates).
      const dateIso = time !== null && sort === "taken_at" ? d!.toISOString().slice(0, 10) : null;
      group = { label, dateIso, assets: [], latest: time };
      groupsByLabel.set(label, group);
    }
    group.assets.push(asset);
    if (time !== null) group.latest = group.latest === null ? time : Math.max(group.latest, time);
  }
  const groups = Array.from(groupsByLabel.values());
  if (sortedBy === undefined) {
    // Not sorted by the server: newest day first, an unknown date last.
    groups.sort((a, b) => (a.latest === null ? (b.latest === null ? 0 : 1) : b.latest === null ? -1 : b.latest - a.latest));
  }
  return groups.map(({ label, dateIso, assets: inIt }) => ({ label, dateIso, assets: inIt }));
}

/** A project's clips as their sort shows them (the sort the server says they came in). The server sends them in that
 * sort, oldest first, and they stay in that order. Manual and Date added: one group with no header's words (the page
 * draws no header for it). Date taken: a header for each day, oldest first, and the clips with no date taken last,
 * under Unknown date, once every page is here (complete). The server places those by their file's time, which the
 * page doesn't get, so they come on any page; held back till the end, the grid and the lightbox only ever grow at the
 * end as pages come, and nothing moves under someone looking. */
export function groupProjectAssets(assets: AssetPageItem[], sortOrder: string | undefined, complete: boolean): DateGroup[] {
  if (sortOrder !== "taken_at") return assets.length ? [{ label: "", dateIso: null, assets }] : [];
  const groups = groupAssetsByDate(assets, "taken_at");
  const unknown = groups.findIndex((group) => group.dateIso === null);
  if (unknown < 0) return groups;
  const [undated] = groups.splice(unknown, 1);
  return complete ? [...groups, undated] : groups;
}
