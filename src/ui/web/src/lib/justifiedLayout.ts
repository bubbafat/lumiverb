export interface JustifiedItem {
  aspectRatio: number; // width / height, must be > 0
}

export interface JustifiedRow {
  items: number[]; // indices into the input array
  height: number; // computed row height in px
  widths: number[]; // computed width for each item in px
}

/** A full row is stretched to fill the width, but never past this many times
 * the target height: beyond it the row stays left-aligned at that height. */
export const MAX_STRETCH = 1.5;

/**
 * Lay clips out in rows that fill the width, each near the target height.
 *
 * When the next clip would overflow a row, the row either closes without it
 * (and is stretched to fill) or takes it too (and shrinks): whichever lands
 * nearer the target height as drawn, compared as a ratio. Always closing without it
 * stretched a lone 16:9 clip on a 702 px wide grid (a phone held sideways) to
 * 395 px, 1.8 times the 220 target and taller than the screen, where the two
 * side by side are 196. No row is wider than the container, the last one
 * included, and none is taller than MAX_STRETCH times the target.
 */
export function computeJustifiedRows(
  items: JustifiedItem[],
  containerWidth: number,
  targetRowHeight: number,
  minAspectRatio = 0.5,
  maxAspectRatio = 3.0,
  gap = 4,
): JustifiedRow[] {
  if (containerWidth <= 0 || items.length === 0) return [];

  const clamped: number[] = items.map((item) => {
    const ar = item.aspectRatio > 0 ? item.aspectRatio : 4 / 3;
    return Math.min(Math.max(ar, minAspectRatio), maxAspectRatio);
  });

  // The height at which these clips, side by side, fill the width exactly.
  const fillHeight = (count: number, aspectSum: number) =>
    Math.max(containerWidth - gap * Math.max(count - 1, 0), 1) / aspectSum;

  const rows: JustifiedRow[] = [];
  let currentItems: number[] = [];
  let currentAspectSum = 0;

  const pushRow = (indices: number[], aspectSum: number, isLastRow: boolean) => {
    if (indices.length === 0) return;
    const fill = fillHeight(indices.length, aspectSum);
    // A last row isn't stretched, only shrunk if it would be wider than the
    // container (one wide clip at a large zoom); a full row fills the width,
    // up to MAX_STRETCH times the target.
    const height = isLastRow
      ? Math.min(targetRowHeight, fill)
      : Math.min(fill, targetRowHeight * MAX_STRETCH);
    rows.push({
      items: [...indices],
      height,
      widths: indices.map((idx) => clamped[idx] * height),
    });
  };

  for (let i = 0; i < clamped.length; i++) {
    const ar = clamped[i];
    const nextItems = [...currentItems, i];
    const naturalWidthAtTarget =
      (currentAspectSum + ar) * targetRowHeight + gap * (nextItems.length - 1);

    if (naturalWidthAtTarget <= containerWidth || currentItems.length === 0) {
      currentItems = nextItems;
      currentAspectSum += ar;
      continue;
    }
    // Each as it would be drawn: a stretch past MAX_STRETCH is drawn at it.
    // Compared uncapped, a narrow photo before a panorama at the largest
    // zoom shrank both to under half the target, where alone it's 1.5x.
    const stretched = Math.min(fillHeight(currentItems.length, currentAspectSum),
                               targetRowHeight * MAX_STRETCH);
    const shrunk = fillHeight(nextItems.length, currentAspectSum + ar);
    if (stretched / targetRowHeight <= targetRowHeight / shrunk) {
      pushRow(currentItems, currentAspectSum, false);
      currentItems = [i];
      currentAspectSum = ar;
    } else {
      pushRow(nextItems, currentAspectSum + ar, false);
      currentItems = [];
      currentAspectSum = 0;
    }
  }

  // Last row: not stretched, left-aligned at the target height (or less).
  pushRow(currentItems, currentAspectSum, true);

  return rows;
}
