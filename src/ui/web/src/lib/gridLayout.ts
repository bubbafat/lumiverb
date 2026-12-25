import type { GridLayout } from "./bestMatches";

/** Between tiles, and between rows (each row's height has its own in it). */
export const ROW_GAP = 4;
/** At or below this width, a phone's grid of square tiles; above it, rows as wide as the page. */
const PHONE_GRID_WIDTH = 700;

/** What the zoom slider picks, small to large; the middle one to start with. */
const ZOOM_LEVELS = [
  { justifiedHeight: 120, fixedCellWidth: 100 },
  { justifiedHeight: 170, fixedCellWidth: 130 },
  { justifiedHeight: 220, fixedCellWidth: 150 },
  { justifiedHeight: 300, fixedCellWidth: 200 },
  { justifiedHeight: 420, fixedCellWidth: 280 },
] as const;
export const DEFAULT_ZOOM = 2;

/** How a grid this wide lays out its clips at this zoom. */
export function gridLayout(width: number, zoom: number): GridLayout {
  const { justifiedHeight, fixedCellWidth } = ZOOM_LEVELS[zoom] ?? ZOOM_LEVELS[DEFAULT_ZOOM];
  if (width > PHONE_GRID_WIDTH) return { kind: "justified", rowHeight: justifiedHeight };
  const columns = Math.max(2, Math.floor(width / fixedCellWidth));
  return { kind: "fixed", columns, rowHeight: Math.floor((width - ROW_GAP * (columns - 1)) / columns) };
}
