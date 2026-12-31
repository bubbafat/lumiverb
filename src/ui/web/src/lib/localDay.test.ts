import { afterEach, describe, expect, it, vi } from "vitest";
import { localDay } from "./localDay";

afterEach(() => vi.unstubAllEnvs());

describe("the day where the viewer is", () => {
  it.each(["Europe/Berlin", "America/New_York", "Pacific/Auckland", "Pacific/Honolulu", "UTC"])(
    "is the same all day in %s",
    (zone) => {
      vi.stubEnv("TZ", zone);
      expect(Intl.DateTimeFormat().resolvedOptions().timeZone).toBe(zone);
      for (const hour of [0, 1, 9, 12, 21, 23]) expect(localDay(new Date(2026, 11, 6, hour, 30))).toBe("2026-12-06");
    },
  );
});
