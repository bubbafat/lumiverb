import { afterEach, describe, expect, it, vi } from "vitest";
import type { AssetPageItem } from "../api/types";
import { groupAssetsByDate, groupProjectAssets } from "./groupByDate";

function clip(id: string, dates: Partial<Pick<AssetPageItem, "taken_at" | "created_at" | "changed_at">>): AssetPageItem {
  return {
    asset_id: id, rel_path: `${id}.jpg`, file_size: 1, file_mtime: null, content_hash: null, media_type: "image",
    width: null, height: null, taken_at: null, status: "ready", duration_sec: null, camera_make: null,
    camera_model: null, iso: null, aperture: null, focal_length: null, focal_length_35mm: null, lens_model: null,
    flash_fired: null, gps_lat: null, gps_lon: null, created_at: null, changed_at: null, ...dates,
  };
}

const ids = (groups: ReturnType<typeof groupAssetsByDate>) => groups.map((g) => g.assets.map((a) => a.asset_id));

describe("groupAssetsByDate", () => {
  it("groups a browse by the date it's sorted by, in the order the server sent", () => {
    // Last modified, newest first: their taken dates say nothing about it.
    const sorted = [
      clip("a", { changed_at: "2026-10-20T21:00:00Z", taken_at: "2019-05-01T10:00:00Z" }),
      clip("b", { changed_at: "2026-10-20T08:00:00Z", taken_at: "2024-01-01T10:00:00Z" }),
      clip("c", { changed_at: "2026-10-18T12:00:00Z", taken_at: "2024-01-01T11:00:00Z" }),
    ];
    const groups = groupAssetsByDate(sorted, "changed_at");
    expect(ids(groups)).toEqual([["a", "b"], ["c"]]);
    expect(groups.map((g) => g.dateIso)).toEqual([null, null]); // only a taken date's header filters by its day
  });

  it("keeps an ascending sort ascending", () => {
    const oldestFirst = [
      clip("old", { taken_at: "2020-01-01T12:00:00Z" }),
      clip("new", { taken_at: "2026-01-01T12:00:00Z" }),
    ];
    const groups = groupAssetsByDate(oldestFirst, "taken_at");
    expect(ids(groups)).toEqual([["old"], ["new"]]);
    expect(groups[0].dateIso).toBe("2020-01-01");
  });

  it("keeps a sort that isn't by a date as one group, in its order", () => {
    const bySize = [clip("big", { taken_at: "2020-01-01T12:00:00Z" }), clip("small", { taken_at: "2026-01-01T12:00:00Z" })];
    expect(groupAssetsByDate(bySize, "file_size")).toEqual([{ label: "", dateIso: null, assets: bySize }]);
  });

  it("groups clips in their own order (a project's) by taken date, newest day first, an unknown date last", () => {
    const projectOrder = [
      clip("undated", {}),
      clip("old", { taken_at: "2020-01-01T12:00:00Z" }),
      clip("new", { taken_at: "2026-01-01T12:00:00Z" }),
    ];
    const groups = groupAssetsByDate(projectOrder);
    expect(ids(groups)).toEqual([["new"], ["old"], ["undated"]]);
    expect(groups[2].label).toBe("Unknown date");
  });
});

describe("whose day a clip is under", () => {
  afterEach(() => vi.unstubAllEnvs());
  // Just after midnight and just before the next one, by the camera's clock: one day.
  const day = ["2025-11-14T00:30:00+00:00", "2025-11-14T23:30:00+00:00"];

  it.each(["America/New_York", "UTC", "Asia/Tokyo"])("a taken date's is the camera's, seen from %s", (zone) => {
    vi.stubEnv("TZ", zone);
    const taken = day.map((at) => clip(at, { taken_at: at }));
    for (const sortedBy of ["taken_at", undefined]) {
      const groups = groupAssetsByDate(taken, sortedBy);
      expect(groups.map((g) => [g.label, g.dateIso, g.assets.length])).toEqual([["Friday, November 14, 2025", "2025-11-14", 2]]);
    }
  });

  it("an added date's is the viewer's: it's a moment here, not a camera's clock", () => {
    vi.stubEnv("TZ", "America/New_York");
    const groups = groupAssetsByDate([clip("a", { created_at: day[0] })], "created_at");
    expect(groups.map((g) => g.label)).toEqual(["Thursday, November 13, 2025"]);
  });
});

describe("each day's words, worked out once", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  const words = { weekday: "long", year: "numeric", month: "long", day: "numeric" } as const;
  // Moments over eight years, and either side of New York's clock changes and of midnight in UTC, New York and Tokyo.
  const moments: string[] = [];
  let seed = 7;
  for (let i = 0; i < 400; i++) {
    seed = (seed * 1103515245 + 12345) % 2 ** 31;
    moments.push(new Date(Date.UTC(2019, 0, 1) + (seed % (8 * 365 * 24 * 60)) * 60_000).toISOString());
  }
  for (const edge of ["2025-03-09T06:59:00Z", "2025-03-09T07:01:00Z", "2025-11-02T05:30:00Z", "2025-11-02T06:30:00Z",
    "2024-12-31T23:59:59Z", "2025-01-01T00:00:00Z", "2025-01-01T04:59:00Z", "2025-01-01T05:01:00Z",
    "2025-06-30T14:59:00Z", "2025-06-30T15:01:00Z", "2024-02-29T12:00:00Z"]) moments.push(edge);

  it.each(["America/New_York", "UTC", "Asia/Tokyo"])("puts each clip under the words its own date gives, seen from %s", (zone) => {
    vi.stubEnv("TZ", zone);
    for (const sortedBy of ["taken_at", "created_at", "changed_at", undefined]) {
      const field = sortedBy === "created_at" ? "created_at" : sortedBy === "changed_at" ? "changed_at" : "taken_at";
      // Newest first, as the server sends a sort by date; a project's own order is left as it is.
      const inOrder = sortedBy === undefined ? moments : [...moments].sort().reverse();
      const clips = inOrder.map((at, i) => clip(String(i), { [field]: at }));
      const groups = groupAssetsByDate(clips, sortedBy);
      const timeZone = field === "taken_at" ? "UTC" : undefined;
      for (const group of groups) {
        for (const a of group.assets) {
          expect(group.label).toBe(new Date(a[field]!).toLocaleDateString("en-US", { ...words, timeZone }));
        }
      }
      if (sortedBy !== undefined) expect(groups.flatMap((g) => g.assets)).toEqual(clips); // in the order they came
    }
  });

  it("makes one formatter a call and words each day once, not once a clip", () => {
    const Real = Intl.DateTimeFormat;
    let made = 0;
    let worded = 0;
    class Counting extends Real {
      constructor(...args: ConstructorParameters<typeof Real>) {
        super(...args);
        made += 1;
      }
      format(date?: Date | number) {
        worded += 1;
        return super.format(date);
      }
    }
    // The real Intl, but for its date formatter: its own properties aren't enumerable, so a spread would drop them.
    vi.stubGlobal("Intl", Object.assign(Object.create(Intl), { DateTimeFormat: Counting }));
    // 1,000 clips, 40 a day over 25 days.
    const clips = Array.from({ length: 1000 }, (_, i) =>
      clip(String(i), { taken_at: new Date(Date.UTC(2025, 0, 1) + Math.floor(i / 40) * 86_400_000 + (i % 40) * 600_000).toISOString() }));
    const groups = groupAssetsByDate(clips, "taken_at");
    expect(groups).toHaveLength(25);
    expect([made, worded]).toEqual([1, 25]);
  });
});

describe("groupProjectAssets", () => {
  // As the server sends a project's clips: oldest first by date taken, undated ones by their file's time.
  const sent = [
    clip("a", { taken_at: "2024-06-12T09:00:00Z" }),
    clip("u1", {}),
    clip("b", { taken_at: "2024-06-12T18:00:00Z" }),
    clip("c", { taken_at: "2024-07-01T10:00:00Z" }),
    clip("u2", {}),
  ];

  it("keeps a manual or date-added project as one group in the order it came, with no header's words", () => {
    for (const sort of ["manual", "added_at", undefined]) {
      const groups = groupProjectAssets(sent, sort, true);
      expect(groups.map((g) => [g.label, g.dateIso])).toEqual([["", null]]);
      expect(ids(groups)).toEqual([["a", "u1", "b", "c", "u2"]]);
    }
  });

  it("groups a project sorted by date taken by day, oldest first as it came, and an unknown date last", () => {
    const groups = groupProjectAssets(sent, "taken_at", true);
    expect(ids(groups)).toEqual([["a", "b"], ["c"], ["u1", "u2"]]);
    expect(groups.map((g) => g.dateIso)).toEqual(["2024-06-12", "2024-07-01", null]);
    expect(groups[2].label).toBe("Unknown date");
  });

  it("holds back the clips with no date taken till every page is here, so pages only add at the end", () => {
    expect(ids(groupProjectAssets(sent, "taken_at", false))).toEqual([["a", "b"], ["c"]]);
    expect(ids(groupProjectAssets(sent.filter((a) => a.taken_at), "taken_at", false))).toEqual([["a", "b"], ["c"]]);
    // A flat grid has nothing to hold back.
    expect(ids(groupProjectAssets(sent, "manual", false))).toEqual([["a", "u1", "b", "c", "u2"]]);
  });

  it("has no group for no clips", () => {
    expect(groupProjectAssets([], "manual", true)).toEqual([]);
    expect(groupProjectAssets([], "taken_at", true)).toEqual([]);
  });
});
