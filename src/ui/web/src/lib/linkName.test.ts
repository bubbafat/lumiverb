import { describe, expect, it } from "vitest";
import type { LinkOpens } from "../api/client";
import { linkGoesTo, linkName } from "./linkName";

describe("a link's name", () => {
  // As tests/test_named_links.py has them for the server.
  it.each([
    ["Picture of me", "picture-of-me"], ["picture-of-me", "picture-of-me"], ["  Me!  ", "me"],
    ["Café à Paris", "cafe-a-paris"], ["IMG_1234.jpg", "img-1234-jpg"], ["a/../b", "a-b"], ["2026", "2026"],
    ["--", ""], ["", ""], ["写真", ""],
  ])("%j is kept as %j", (typed, kept) => {
    expect(linkName(typed)).toBe(kept);
  });
});

describe("where a link goes", () => {
  const link = { name: "x", asset_id: null, library_id: null, project_id: null, public_page: false };
  it.each([
    [{ ...link, kind: "asset", asset_id: "ast_1", library_id: "lib_1" }, "/libraries/lib_1/browse?asset=ast_1"],
    [{ ...link, kind: "library", library_id: "lib_1" }, "/libraries/lib_1/browse"],
    [{ ...link, kind: "project", project_id: "prj_1" }, "/projects/prj_1"],
    [{ ...link, kind: "project", project_id: "prj_1", public_page: true }, "/public/projects/prj_1"],
  ] as [LinkOpens, string][])("%j", (opens, path) => {
    expect(linkGoesTo(opens)).toBe(path);
  });
});
