/** Reports from public pages' visitors: the server's routers/reports.py. */
import type { ReportItem, ReportReason } from "../api/client";
import { apiPath } from "../api/paths";

/** The guide's section on them (docs/guide/ratings-projects-sharing.md): tests/test_docs_site.py checks it's there. */
export const REPORTS_HELP = "https://docs.lumiverb.io/ratings-projects-sharing.html#reports-from-visitors";

export const REASONS: [ReportReason, string][] = [
  ["me", "I'm in this"],
  ["mine", "It's mine"],
  ["harmful", "Harmful or illegal"],
  ["other", "Something else"],
];

/** Why it was reported: "I'm in this · Something else (3)". */
export function reasonsSaid(reasons: Partial<Record<ReportReason, number>>): string {
  return REASONS.flatMap(([reason, said]) => {
    const times = reasons[reason] ?? 0;
    return times ? [times > 1 ? `${said} (${times})` : said] : [];
  }).join(" · ");
}

/** The photo where an admin can act on it: open in its project, or in its library. */
export function reportOpens(item: ReportItem): string {
  const page = item.place === "project" ? apiPath`/projects/${item.place_id}` : apiPath`/libraries/${item.library_id}/browse`;
  return `${page}?${new URLSearchParams({ asset: item.asset_id })}`;
}
