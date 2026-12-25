import { describe, expect, it } from "vitest";
import { fromOldAddress } from "./oldBrowseAddress";

const today = (old: string) => {
  const params = fromOldAddress(new URLSearchParams(old));
  return params && decodeURIComponent(params.toString());
};

describe("an old browse address", () => {
  it.each([
    ["favorite=true", "f=favorite:yes"],
    ["has_gps=false", "f=has_gps:no"],
    ["q=boat&media_type=video&sort=file_size", "sort=file_size&f=query:boat&f=media:video"],
    ["library_id=lib_1&person_id=per_1", "f=library:lib_1&f=person:per_1"],
    ["iso_min=100&iso_max=400", "f=iso:100-400"],
    ["star_min=4", "f=stars:4+"],
    ["aperture_max=2.8", "f=aperture:-2.8"],
    ["focal_length_min=50&focal_length_max=50", "f=focal_length:50"],
    ["date_from=2026-04-01", "f=date:2026-04-01,"],
    ["near_lat=1.5&near_lon=2.5", "f=near:1.5,2.5,1"],
    ["f=tag:sea&tag=boat&path=2026/trip", "f=tag:sea&path=2026/trip&f=tag:boat"],
  ])("%s is %s", (old, now) => {
    expect(today(old)).toBe(now);
    expect(today(now), "and that's left as it is").toBeNull();
  });

  it("leaves today's alone", () => {
    expect(today("")).toBeNull();
    expect(today("f=query:boat&sort=file_size&dir=asc&path=a/b&asset=ast_1")).toBeNull();
  });
});
