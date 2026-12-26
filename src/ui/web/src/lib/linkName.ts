/** Named links (/media/<name>): the server's routers/links.py. */
import type { LinkOpens } from "../api/client";
import { apiPath } from "../api/paths";

/** The guide's section on them (docs/guide/ratings-projects-sharing.md): tests/test_docs_site.py checks it's there. */
export const LINKS_HELP = "https://docs.lumiverb.io/ratings-projects-sharing.html#named-links";

/** A name as the server keeps it (repository/named_links.py link_name), to show while it's typed: "Picture of me" is
 * "picture-of-me". Lowercase letters, numbers and hyphens; "" when that leaves nothing. */
export function linkName(typed: string): string {
  return typed.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

/** A name's address, as it's sent to people: at the address this page is open at. */
export function linkUrl(name: string): string {
  return `${window.location.origin}/media/${name}`;
}

/** A photo's or a video's own page: its library's, with it open. */
export function clipPage(clip: { asset_id: string; library_id: string }): string {
  return `${apiPath`/libraries/${clip.library_id}/browse`}?${new URLSearchParams({ asset: clip.asset_id })}`;
}

/** The page a link goes to, as its own address is. */
export function linkGoesTo(link: LinkOpens): string {
  if (link.kind === "project") {
    return link.public_page ? apiPath`/public/projects/${link.project_id!}` : apiPath`/projects/${link.project_id!}`;
  }
  if (link.kind === "asset") return clipPage({ asset_id: link.asset_id!, library_id: link.library_id! });
  return apiPath`/libraries/${link.library_id!}/browse`;
}
