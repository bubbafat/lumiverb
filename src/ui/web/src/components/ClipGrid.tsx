import { useCallback, useEffect, useLayoutEffect, useMemo, useState, type ComponentProps, type CSSProperties } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type { AssetPageItem } from "../api/types";
import { searchRows } from "../lib/bestMatches";
import { gridLayout, ROW_GAP } from "../lib/gridLayout";
import type { DateGroup } from "../lib/groupByDate";
import type { BestMatches } from "../lib/useBestMatches";
import { loadNextPage, useLoadMore, type NextPage } from "../lib/useLoadMore";
import { useScrollAnchor } from "../lib/useScrollAnchor";
import type { UseSelectionReturn } from "../lib/useSelection";
import { withoutEmptyHeaders, type VirtualRowKind } from "../lib/virtualRows";
import { AssetCell } from "./AssetCell";
import { NewClipsPill } from "./NewClipsPill";

/** What the page says of a tile; the grid does the rest (its place, its size, picking it). */
type Tile = Pick<
  ComponentProps<typeof AssetCell>,
  "isPublic" | "publicLibraryId" | "publicProjectId" | "rating" | "onFavoriteToggle" | "libraryName"
>;

const NO_BEST: BestMatches = { items: [], total: 0, open: false, loading: false, showMore: () => {} };

interface ClipGridProps {
  /** The clips, under a header for each day. */
  days: DateGroup[];
  /** A search's best matches, shown first. None: a page that isn't searched. */
  best?: BestMatches;
  zoom: number;
  /** What scrolls the page. */
  scroller: HTMLElement | null;
  /** The grid's own box, narrower than what scrolls: the page pads it. The page keeps it (as state: the grid comes
   * once there are clips), for the viewer to give focus back to. */
  gridEl: HTMLDivElement | null;
  onGridEl: (el: HTMLDivElement | null) => void;
  /** What's asked for. Another query's clips start where they start; the same one's, changed, stay in place. */
  asked: string;
  /** The list, whose next page it loads as the end comes near. */
  list: NextPage;
  tile?: (clip: AssetPageItem) => Tile;
  /** From the best matches, or from the days. */
  onOpen: (clip: AssetPageItem, fromBest: boolean) => void;
  /** To one day alone. None: a day's header is only its words. */
  onDay?: (day: string) => void;
  /** Whether clips in no days (a sort by name, say) have a header all the same, wordless: how many, and picking them
   * all. */
  wordlessHeader?: boolean;
  /** Picking clips, one by one or a day at a time. None: they're only looked at. */
  selection?: UseSelectionReturn;
}

/**
 * A page's clips (all photos, a library, a project): rows of tiles under a header for each day, a search's best
 * matches first. Only the rows on screen are drawn.
 */
export function ClipGrid({
  days, best = NO_BEST, zoom, scroller, gridEl, onGridEl, asked, list, tile, onOpen, onDay, wordlessHeader = false, selection,
}: ClipGridProps) {
  // Measured before it's painted, so the rows are there from the first frame.
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    if (!gridEl) return;
    setWidth(gridEl.getBoundingClientRect().width);
    const sizes = new ResizeObserver((entries) => setWidth(entries[0]?.contentRect.width ?? 0));
    sizes.observe(gridEl);
    return () => sizes.disconnect();
  }, [gridEl]);

  const { items: bestItems, total: bestTotal, open: bestOpen } = best;
  const { groups, rows } = useMemo(() => {
    if (width <= 0) return { groups: days, rows: [] as VirtualRowKind[] };
    const all = searchRows(bestItems, bestTotal, bestOpen, days, width, gridLayout(width, zoom), ROW_GAP);
    return wordlessHeader ? all : { ...all, rows: withoutEmptyHeaders(all.rows) };
  }, [days, bestItems, bestTotal, bestOpen, width, zoom, wordlessHeader]);

  // A new key function for every new set of rows: the virtualizer only
  // re-reads row heights when its count or key function changes, so a
  // refresh that keeps the row count would otherwise keep the old heights.
  const rowKey = useCallback((index: number) => index, [rows]); // eslint-disable-line react-hooks/exhaustive-deps
  const drawn = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller,
    estimateSize: (index) => rows[index]?.height ?? 0,
    getItemKey: rowKey,
    overscan: 3,
  });
  const height = drawn.getTotalSize();

  // A refresh that adds clips above a scrolled grid (newest first, during an
  // ingest) or takes some away keeps the first clip on screen where it was,
  // and a pill counts the clips it added above.
  const { newAbove, showNewAbove } = useScrollAnchor(scroller, gridEl, rows, groups, asked);
  useLoadMore(scroller, list, height);

  // The clips come a page at a time, so the last day loaded may go on.
  const goesOn = (group: DateGroup) => !!list.hasNextPage && group === days[days.length - 1];
  // Picked whole, a day that goes on has the rest of it loaded, and picked as it comes.
  const pickDay = (day: DateGroup, clipIds: string[]) => {
    selection?.pick(clipIds);
    if (!goesOn(day)) return;
    selection?.setPicking({ day: day.label, had: new Set(clipIds) });
    loadNextPage(list);
  };
  const unpickDay = (day: DateGroup, clipIds: string[]) => {
    selection?.unpick(clipIds);
    if (selection?.picking?.day === day.label) selection.setPicking(null);
  };
  useEffect(() => {
    if (!selection?.picking) return;
    const { day: label, had } = selection.picking;
    const day = days.find((one) => one.label === label);
    if (!day || !selection.isActive) { // gone, or every clip of it let go of
      selection.setPicking(null);
      return;
    }
    const came = day.assets.map((clip) => clip.asset_id).filter((id) => !had.has(id));
    if (came.length) selection.pick(came);
    if (!goesOn(day)) selection.setPicking(null);
    else if (came.length) selection.setPicking({ day: label, had: new Set([...had, ...came]) });
    else if (!list.isFetching && !list.isFetchNextPageError) loadNextPage(list);
  }); // looked at after every render: it's nothing to do but while a day is being picked

  return (
    <div ref={onGridEl} tabIndex={-1} className="outline-hidden" style={{ width: "100%" }}>
      <NewClipsPill count={newAbove} onClick={showNewAbove} />
      <div style={{ height, width: "100%", position: "relative" }}>
        {drawn.getVirtualItems().map(({ index, key, size, start }) => {
          const row = rows[index];
          const group = row && groups[row.groupIndex];
          if (!row || !group) return null;
          const place: CSSProperties = {
            position: "absolute", top: 0, left: 0, width: "100%", height: size, transform: `translateY(${start}px)`,
          };

          if (row.type === "header") {
            const clipIds = group.assets.map((clip) => clip.asset_id);
            const more = goesOn(group);
            // A day whose rest didn't load isn't picked whole: a click on it tries again.
            const coming = selection?.picking?.day === group.label && (list.isFetchingNextPage || !list.isFetchNextPageError);
            const picked = !!selection && clipIds.every((id) => selection.has(id)) && (!more || coming);
            return (
              <div key={key} style={place} className="flex items-end">
                <GridHeader
                  label={row.label}
                  day={row.dateIso}
                  count={more ? `${clipIds.length}+` : row.count ?? clipIds.length}
                  onDay={onDay}
                  picked={picked}
                  picking={selection?.isActive}
                  onPick={selection && (() => (picked ? unpickDay : pickDay)(group, clipIds))}
                />
              </div>
            );
          }
          if (row.type === "more") {
            return (
              <div key={key} style={place} className="flex items-center justify-center">
                <button
                  type="button"
                  onClick={best.showMore}
                  disabled={best.loading}
                  className="rounded-full border border-gray-600 px-6 py-1.5 text-sm font-medium text-indigo-300 hover:bg-gray-800 disabled:opacity-50"
                >
                  More
                </button>
              </div>
            );
          }

          // Opened from the best matches, the lightbox steps through them.
          const fromBest = groups !== days && row.groupIndex === 0;
          const { items, widths, height: tileHeight } = row.justifiedRow;
          let x = 0;
          return (
            <div key={key} style={place}>
              <div className="relative" style={{ height: tileHeight, marginTop: ROW_GAP }}>
                {items.map((at, i) => {
                  const clip = group.assets[at];
                  if (!clip) return null;
                  const left = x;
                  x += widths[i] + ROW_GAP;
                  // A phone's best matches: the last tile says how many more, and shows them.
                  const more = row.more && i === items.length - 1 ? row.more : null;
                  return (
                    <div key={clip.asset_id} className="absolute" style={{ left, top: 0, width: widths[i], height: "100%" }}>
                      <AssetCell
                        {...tile?.(clip)}
                        asset={clip}
                        aspectRatio={widths[i] / tileHeight}
                        onClick={() => (more ? best.showMore() : onOpen(clip, fromBest))}
                        selected={selection?.has(clip.asset_id)}
                        selectionActive={selection?.isActive}
                        onSelect={selection && ((e) => selection.toggle(clip.asset_id, { shiftKey: e.shiftKey }))}
                      />
                      {more && (
                        <div className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-lg bg-black/60 text-2xl font-semibold text-white">
                          +{more}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>

      {list.isFetchingNextPage && (
        <div className="flex justify-center py-4">
          <div className="h-8 w-8 animate-spin rounded-full border-2 border-gray-600 border-t-indigo-500" aria-hidden />
        </div>
      )}
    </div>
  );
}

interface GridHeaderProps extends Pick<ClipGridProps, "onDay"> {
  label: string;
  /** The day it's for, to browse alone; null for the best matches, a day that isn't known, or another sort. */
  day: string | null;
  /** How many it has: "100+" while more of it may come. */
  count: number | string;
  picked: boolean;
  /** Whether anything is picked: every header then shows its box. */
  picking?: boolean;
  /** Pick the whole day, or let go of it. None: the clips are only looked at. */
  onPick?: () => void;
}

function GridHeader({ label, day, count, onDay, picked, picking, onPick }: GridHeaderProps) {
  return (
    <div className="flex items-center gap-1">
      {onPick ? (
        <button
          type="button"
          onClick={onPick}
          className="group flex items-center gap-2 px-1 py-2 text-sm font-semibold text-gray-400 hover:text-gray-200"
        >
          <span className={`inline-flex h-4 w-4 items-center justify-center rounded border transition-all ${
            picked
              ? "border-indigo-500 bg-indigo-600"
              : "border-gray-600 opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100"
          } ${picking ? "opacity-100" : ""}`}>
            {picked && (
              <svg className="h-2.5 w-2.5 text-white" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                <polyline points="20 6 9 17 4 12" />
              </svg>
            )}
          </span>
          {label}
        </button>
      ) : (
        <span className="px-1 py-2 text-sm font-semibold text-gray-400">{label}</span>
      )}
      <span className="rounded-full bg-gray-700 px-2 py-0.5 text-xs text-gray-400">{count}</span>
      {day && onDay && (
        <button
          type="button"
          title="Browse all photos from this date"
          onClick={() => onDay(day)}
          className="p-1 text-gray-500 hover:text-indigo-400 transition-colors"
        >
          <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
            <path d="M5 12h14M12 5l7 7-7 7" />
          </svg>
        </button>
      )}
    </div>
  );
}
