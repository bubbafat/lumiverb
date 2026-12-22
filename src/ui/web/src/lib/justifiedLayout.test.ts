import { describe, expect, it } from "vitest";
import { computeJustifiedRows, MAX_STRETCH, type JustifiedRow } from "./justifiedLayout";

const GAP = 4;
const ar = (...ratios: number[]) => ratios.map((aspectRatio) => ({ aspectRatio }));
const rowWidth = (row: JustifiedRow) => row.widths.reduce((a, b) => a + b, 0) + GAP * (row.items.length - 1);

/** A seeded mix of upright photos, landscape photos, 16:9 clips and panoramas. */
function library(count: number, seed: number) {
  const shapes = [2 / 3, 3 / 4, 1, 4 / 3, 3 / 2, 16 / 9, 2.4, 3.2];
  let s = seed;
  return Array.from({ length: count }, () => {
    s = (s * 1103515245 + 12345) % 2 ** 31;
    return { aspectRatio: shapes[s % shapes.length] };
  });
}

describe("justified rows", () => {
  it("put two 16:9 clips side by side on a phone held sideways, not one stretched taller than the screen", () => {
    // 702 px: the grid on a 750 px wide phone, sideways. Alone and stretched, the
    // first clip was 702 x 395; together they're about 196 tall.
    const rows = computeJustifiedRows(ar(16 / 9, 16 / 9, 16 / 9, 16 / 9), 702, 220);
    expect(rows.map((r) => r.items)).toEqual([[0, 1], [2, 3]]);
    expect(rows[0].height).toBeCloseTo(698 / (32 / 9), 5);
    expect(rowWidth(rows[0])).toBeCloseTo(702, 5);
  });

  it("close a row without the next clip when stretching lands nearer the target than shrinking", () => {
    // Three 4:3 photos at 220 are 888 wide of 900: stretched a little (1.01x)
    // beats taking a fourth and shrinking to 0.76x.
    const rows = computeJustifiedRows(ar(4 / 3, 4 / 3, 4 / 3, 4 / 3), 900, 220);
    expect(rows[0].items).toEqual([0, 1, 2]);
    expect(rows[0].height).toBeCloseTo(892 / 4, 5);
    expect(rows[1]).toEqual({ items: [3], height: 220, widths: [(4 / 3) * 220] });
  });

  it("leave a computer's rows of ordinary photos as they were", () => {
    // Five 3:2 photos at 150 are 1141 of 1200: stretched 1.05x beats a sixth, shrunk to 0.87x.
    const rows = computeJustifiedRows(ar(...Array(10).fill(3 / 2)), 1200, 150);
    expect(rows.map((r) => r.items.length)).toEqual([5, 5]);
    expect(rows[0].height).toBeCloseTo((1200 - 4 * GAP) / (5 * 1.5), 5);
    expect(rows[1].height).toBe(150);
  });

  it("never stretch a full row past MAX_STRETCH times the target: it stays left-aligned at that height", () => {
    // A 2.1:1 photo, then a panorama (clamped to 3): alone the first would be
    // 1.52x the target, with the panorama 0.62x, so it closes alone, capped at 1.5x.
    const rows = computeJustifiedRows(ar(2.1, 3), 702, 220);
    expect(rows[0].items).toEqual([0]);
    expect(rows[0].height).toBe(220 * MAX_STRETCH);
    expect(rowWidth(rows[0])).toBeLessThan(702);
  });

  it("weigh a stretch as drawn, capped, against shrinking (table review)", () => {
    // At the largest zoom, an upright photo (0.5) then a panorama (3): alone the photo
    // would stretch to 1404 (3.3x) but is drawn at 630 (1.5x); with the panorama, both
    // shrink to 199 (0.47x). Drawn at 1.5x is nearer, so it closes alone.
    const rows = computeJustifiedRows(ar(0.5, 3), 702, 420);
    expect(rows.map((r) => r.items)).toEqual([[0], [1]]);
    expect(rows[0].height).toBe(420 * MAX_STRETCH);
    expect(rows[1].height).toBeCloseTo(702 / 3, 5);
  });

  it("shrink a last row that would be wider than the container, at a large zoom", () => {
    // One 16:9 clip at 420 is 747 wide: the page scrolled sideways on a 702 px grid.
    const rows = computeJustifiedRows(ar(16 / 9), 702, 420);
    expect(rows).toHaveLength(1);
    expect(rowWidth(rows[0])).toBeCloseTo(702, 5);
    expect(rows[0].height).toBeCloseTo(702 / (16 / 9), 5);
  });

  it("keep every clip, in order, with every row inside the width and inside the height limits", () => {
    for (const width of [702, 750, 768, 1024, 1440]) {
      for (const target of [120, 170, 220, 300, 420]) {
        for (const seed of [1, 7, 42]) {
          const items = library(60, seed);
          const rows = computeJustifiedRows(items, width, target);
          expect(rows.flatMap((r) => r.items)).toEqual(items.map((_, i) => i));
          rows.forEach((row, i) => {
            expect(rowWidth(row)).toBeLessThanOrEqual(width + 1e-6);
            expect(row.height).toBeLessThanOrEqual(target * MAX_STRETCH + 1e-6);
            if (i === rows.length - 1) expect(row.height).toBeLessThanOrEqual(target);
            // No full row under 1/MAX_STRETCH of the target, unless it's one clip
            // too wide for the grid even alone (clamped to 3, as the layout does).
            else if (row.height < target / MAX_STRETCH - 1e-6) {
              expect(row.items).toHaveLength(1);
              expect(Math.min(items[row.items[0]].aspectRatio, 3) * target).toBeGreaterThan(width);
            }
          });
        }
      }
    }
  });

  it("are empty with no clips or no width", () => {
    expect(computeJustifiedRows([], 700, 220)).toEqual([]);
    expect(computeJustifiedRows(ar(1), 0, 220)).toEqual([]);
  });
});
