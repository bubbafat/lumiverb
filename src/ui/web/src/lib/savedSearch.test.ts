import { describe, expect, it } from "vitest";
import { sameSearch, savedSearchPage, searchToSave } from "./savedSearch";

const saved = (search: string, libraryId?: string) => searchToSave(new URLSearchParams(search), libraryId);
const filters = (search: string) => new URLSearchParams(search).getAll("f");

describe("a saved search", () => {
  it("on All photos is its address, without the open photo", () => {
    expect(saved("f=media:image&sort=iso&asset=ast_1")).toBe("f=media%3Aimage&sort=iso");
    expect(savedSearchPage("f=media%3Aimage&sort=iso")).toBe("/browse?f=media%3Aimage&sort=iso");
  });

  it("on a library's page keeps the library and folder as filters, and opens there again", () => {
    const kept = saved("path=Trips/Año 1&f=query:a %26 b&f=stars:3%2B&sort=iso&dir=asc&asset=ast_1", "lib_1");
    expect(filters(kept)).toEqual(["library:lib_1", "path:Trips/Año 1", "query:a & b", "stars:3+"]);
    const [page, search] = savedSearchPage(kept).split("?");
    expect(page).toBe("/libraries/lib_1/browse");
    const opened = new URLSearchParams(search);
    expect([opened.get("path"), opened.getAll("f"), opened.get("sort"), opened.get("dir")])
      .toEqual(["Trips/Año 1", ["query:a & b", "stars:3+"], "iso", "asc"]);
    // Opened, it's the same search: the sidebar marks it.
    expect(searchToSave(opened, "lib_1")).toBe(kept);
  });

  it("is the same one whatever order its filters came in", () => {
    // Kept on All photos, narrowed to one library: it opens on that library's page.
    const kept = "f=media%3Aimage&sort=iso&f=library%3Alib_1";
    const [page, search] = savedSearchPage(kept).split("?");
    expect(page).toBe("/libraries/lib_1/browse");
    expect(sameSearch(searchToSave(new URLSearchParams(search), "lib_1"), kept)).toBe(true);
    expect(sameSearch("f=media%3Aimage", "f=media%3Avideo")).toBe(false);
    expect(sameSearch("f=media%3Aimage", "f=media%3Aimage&sort=iso")).toBe(false);
  });

  it("can be only a folder, or only a filter", () => {
    expect(savedSearchPage(saved("path=Trips", "lib_1"))).toBe("/libraries/lib_1/browse?path=Trips");
    expect(savedSearchPage(saved("f=has_faces:yes", "lib_1"))).toBe("/libraries/lib_1/browse?f=has_faces%3Ayes");
  });

  it("takes a folder given as a filter before the page's own, as the page does", () => {
    const kept = saved("path=Trips&f=path:Trips/2026", "lib_1");
    expect(filters(kept)).toEqual(["library:lib_1", "path:Trips/2026"]);
    expect(savedSearchPage(kept)).toBe("/libraries/lib_1/browse?path=Trips%2F2026");
  });
});
