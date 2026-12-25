import { withoutPhoto } from "./useOpenPhoto";

/**
 * The search on a page as Save search keeps it: its filters and sort, without the open photo. On a library's page the
 * library and folder are filters too (f=library:..., f=path:...), so what's kept finds the same clips wherever it's
 * read.
 */
export function searchToSave(params: URLSearchParams, libraryId?: string): string {
  const search = new URLSearchParams(withoutPhoto(params));
  if (!libraryId) return search.toString();
  const filters = search.getAll("f").filter((f) => !f.startsWith("library:"));
  // A folder typed as a filter counts before the page's own, as the page reads it (BrowseView).
  const folder = filters.some((f) => f.startsWith("path:")) ? null : search.get("path");
  search.delete("path");
  search.delete("f");
  const saved = new URLSearchParams([
    ["f", `library:${libraryId}`],
    ...(folder ? [["f", `path:${folder}`]] : []),
    ...filters.map((f) => ["f", f]),
    ...search,
  ]);
  return saved.toString();
}

/** Whether two searches, as kept, are the same one, in whatever order their filters were put on. */
export function sameSearch(a: string, b: string): boolean {
  const parts = (search: string) => JSON.stringify([...new URLSearchParams(search)].map((part) => part.join("=")).sort());
  return parts(a) === parts(b);
}

/** Where a saved search opens: its library's page, in its folder, when it has one; else All photos. */
export function savedSearchPage(saved: string): string {
  const search = new URLSearchParams(saved);
  const filters = search.getAll("f");
  const libraries = filters.filter((f) => f.startsWith("library:"));
  if (libraries.length !== 1) return `/browse?${saved}`;
  search.delete("f");
  let folder: string | undefined;
  const page = new URLSearchParams();
  for (const f of filters) {
    if (f.startsWith("library:")) continue;
    if (f.startsWith("path:") && folder === undefined) folder = f.slice("path:".length);
    else page.append("f", f);
  }
  if (folder) page.set("path", folder);
  for (const [key, value] of search) page.append(key, value);
  const query = page.toString();
  return `/libraries/${encodeURIComponent(libraries[0].slice("library:".length))}/browse${query && `?${query}`}`;
}
