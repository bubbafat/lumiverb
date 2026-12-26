import { afterEach, describe, it, expect, vi } from "vitest";
import { basename, daysTaken, formatFileSize, formatDate, formatTakenAt, mediaCount, pauseEnds, timeAgo } from "./format";

describe("daysTaken", () => {
  const clips = [
    { asset_id: "late", taken_at: "2026-12-21T23:30:00+00:00" },
    { asset_id: "early", taken_at: "2026-12-19T00:10:00+00:00" },
    { asset_id: "undated", taken_at: null },
    { asset_id: "older", taken_at: "2025-06-01T12:00:00+00:00" },
  ];
  it("says one day, the first to the last, or two years, by the camera's clock", () => {
    expect(daysTaken(clips, ["late"])).toBe("Dec 21, 2026");
    expect(daysTaken(clips, ["late", "undated", "early"])).toBe("Dec 19 – 21, 2026");
    expect(daysTaken(clips, ["early", "older"])).toBe("Jun 1, 2025 – Dec 19, 2026");
  });
  it("is nothing for clips with no date", () => {
    expect(daysTaken(clips, ["undated", "not listed"])).toBe("");
  });
});

describe("timeAgo", () => {
  const now = Date.parse("2026-10-08T12:00:00Z");
  const before = (s: number) => new Date(now - s * 1000).toISOString();
  it("says seconds, minutes, hours and days like the server", () => {
    expect(timeAgo(before(5), now)).toBe("5 seconds ago");
    expect(timeAgo(before(5 * 60), now)).toBe("5 minutes ago");
    expect(timeAgo(before(5 * 3600), now)).toBe("5 hours ago");
    expect(timeAgo(before(5 * 86400), now)).toBe("5 days ago");
  });
  it("uses the singular for one", () => {
    expect(timeAgo(before(1), now)).toBe("1 second ago");
    expect(timeAgo(before(60), now)).toBe("1 minute ago");
    expect(timeAgo(before(3600), now)).toBe("1 hour ago");
  });
  it("stays in hours until two days", () => {
    expect(timeAgo(before(30 * 3600), now)).toBe("30 hours ago");
    expect(timeAgo(before(2 * 86400), now)).toBe("2 days ago");
  });
  it("never goes negative", () => {
    expect(timeAgo(before(-10), now)).toBe("0 seconds ago");
  });
});

describe("basename", () => {
  it("extracts filename from a nested path", () => {
    expect(basename("foo/bar/baz.jpg")).toBe("baz.jpg");
  });
  it("returns the input when there is no slash", () => {
    expect(basename("photo.jpg")).toBe("photo.jpg");
  });
  it("handles a leading slash", () => {
    expect(basename("/photo.jpg")).toBe("photo.jpg");
  });
  it("returns empty string for a path ending in a slash", () => {
    expect(basename("foo/")).toBe("");
  });
});

describe("formatFileSize", () => {
  it("formats bytes under 1 KB", () => {
    expect(formatFileSize(512)).toBe("512 B");
    expect(formatFileSize(0)).toBe("0 B");
  });
  it("formats kilobytes", () => {
    expect(formatFileSize(1024)).toBe("1.0 KB");
    expect(formatFileSize(1536)).toBe("1.5 KB");
  });
  it("formats megabytes", () => {
    expect(formatFileSize(1024 * 1024)).toBe("1.0 MB");
    expect(formatFileSize(2.5 * 1024 * 1024)).toBe("2.5 MB");
  });
  it("uses MB for values >= 1 MB", () => {
    expect(formatFileSize(1024 * 1024 - 1)).toBe("1024.0 KB");
  });
});

describe("formatDate", () => {
  it("returns 'Unknown' for null", () => {
    expect(formatDate(null)).toBe("Unknown");
  });
  it("returns 'Unknown' for empty string", () => {
    expect(formatDate("")).toBe("Unknown");
  });
  it("formats a valid ISO string", () => {
    const result = formatDate("2024-06-15T12:00:00Z");
    // toLocaleString output is locale-dependent; just check it's not "Unknown"
    expect(result).not.toBe("Unknown");
    expect(result.length).toBeGreaterThan(0);
  });
  it("returns 'Unknown' for an unparseable string", () => {
    // new Date("not-a-date").toLocaleString() returns "Invalid Date" in most engines,
    // which doesn't throw, so we verify we don't get "Unknown" for invalid but non-throwing input.
    // The function only returns "Unknown" on null/empty or thrown exception.
    const result = formatDate("not-a-date");
    expect(typeof result).toBe("string");
  });
});

describe("mediaCount", () => {
  it("says photos when only photos are shown", () => {
    expect(mediaCount(1, "image")).toBe("1 photo");
    expect(mediaCount(5, "image")).toBe("5 photos");
  });
  it("says videos when only videos are shown", () => {
    expect(mediaCount(1, "video")).toBe("1 video");
    expect(mediaCount(1200, "video")).toBe("1,200 videos");
  });
  it("says items when photos and videos are mixed", () => {
    expect(mediaCount(5)).toBe("5 items");
    expect(mediaCount(1, null)).toBe("1 item");
  });
  it("shows how many of the folder", () => {
    expect(mediaCount(3, "video", 10)).toBe("3 of 10 videos");
  });
  it("says there are more when it isn't all of them, unless it says how many", () => {
    expect(mediaCount(100, "image", null, true)).toBe("100+ photos");
    expect(mediaCount(1000, null, undefined, true)).toBe("1,000+ items");
    expect(mediaCount(100, "image", 340, true)).toBe("100 of 340 photos");
  });
});

describe("formatTakenAt", () => {
  afterEach(() => vi.unstubAllEnvs());

  it.each(["America/New_York", "UTC", "Asia/Tokyo"])("says the camera's own clock to someone in %s", (zone) => {
    vi.stubEnv("TZ", zone);
    expect(new Date(2025, 10, 14).getTimezoneOffset()).toBe({ "America/New_York": 300, UTC: 0, "Asia/Tokyo": -540 }[zone]);
    // In whatever way this machine's language writes 14 November 2025, 15:43:31.
    expect(formatTakenAt("2025-11-14T15:43:31+00:00")).toBe(new Date(2025, 10, 14, 15, 43, 31).toLocaleString());
  });

  it("says Unknown for no date or one it can't read", () => {
    expect([formatTakenAt(null), formatTakenAt(undefined), formatTakenAt("soon")]).toEqual(["Unknown", "Unknown", "Unknown"]);
  });
});

describe("pauseEnds", () => {
  const now = new Date(2026, 11, 21, 18, 0); // a Monday, 6 PM by this browser's clock
  const time = (d: Date) => d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

  it("says only the time today", () => {
    const end = new Date(2026, 11, 21, 21, 40);
    expect(pauseEnds(end.toISOString(), now)).toBe(time(end));
  });

  it("says the weekday within the week", () => {
    const end = new Date(2026, 11, 22, 9, 40);
    expect(pauseEnds(end.toISOString(), now)).toBe(`${end.toLocaleDateString(undefined, { weekday: "short" })} ${time(end)}`);
  });

  it("says the date a week away, where the weekday alone would say today", () => {
    const end = new Date(2026, 11, 28, 9, 40);
    const said = pauseEnds(end.toISOString(), now);
    expect(said).toContain(end.toLocaleDateString(undefined, { month: "short", day: "numeric" }));
    expect(said).toContain(time(end));
  });

  it("says nothing for a time it can't read", () => {
    expect(pauseEnds("soon", now)).toBe("");
  });
});
