import { useState, useCallback, useRef } from "react";

/** A day picked whole, by its header's words, and the clips of it that have been picked so far (one of them let go of
 * since isn't picked again). */
export interface Picking {
  day: string;
  had: Set<string>;
}

export interface UseSelectionReturn {
  /** Currently selected asset IDs */
  selected: Set<string>;
  /** Number of selected items */
  count: number;
  /** Whether any items are selected */
  isActive: boolean;
  /** Toggle a single asset. With shiftKey=true, selects range from last toggled. */
  toggle: (assetId: string, opts?: { shiftKey?: boolean }) => void;
  /** Select these too. */
  pick: (assetIds: string[]) => void;
  /** Let go of these. */
  unpick: (assetIds: string[]) => void;
  /** The day being picked whole while the rest of it loads (ClipGrid), none otherwise. What's selected isn't all
   *  that was asked for until then, so nothing is done with it. */
  picking: Picking | null;
  setPicking: (picking: Picking | null) => void;
  /** Clear all selections */
  clear: () => void;
  /** Check if an asset is selected */
  has: (assetId: string) => boolean;
  /** Get selected IDs as array */
  toArray: () => string[];
}

/**
 * Selection hook for multi-select in asset grids.
 *
 * @param orderedAssetIds - All asset IDs in display order. Used for shift-range selection.
 */
export function useSelection(orderedAssetIds: string[]): UseSelectionReturn {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const lastToggledRef = useRef<string | null>(null);
  const [picking, setPicking] = useState<Picking | null>(null);

  const toggle = useCallback(
    (assetId: string, opts?: { shiftKey?: boolean }) => {
      setSelected((prev) => {
        const next = new Set(prev);

        if (opts?.shiftKey && lastToggledRef.current) {
          // Range select: from last toggled to current
          const fromIdx = orderedAssetIds.indexOf(lastToggledRef.current);
          const toIdx = orderedAssetIds.indexOf(assetId);
          if (fromIdx !== -1 && toIdx !== -1) {
            const start = Math.min(fromIdx, toIdx);
            const end = Math.max(fromIdx, toIdx);
            for (let i = start; i <= end; i++) {
              next.add(orderedAssetIds[i]);
            }
            lastToggledRef.current = assetId;
            return next;
          }
        }

        // Individual toggle
        if (next.has(assetId)) {
          next.delete(assetId);
        } else {
          next.add(assetId);
        }
        lastToggledRef.current = assetId;
        return next;
      });
    },
    [orderedAssetIds],
  );

  const pick = useCallback((assetIds: string[]) => setSelected((prev) => new Set([...prev, ...assetIds])), []);

  const unpick = useCallback((assetIds: string[]) => {
    const gone = new Set(assetIds);
    setSelected((prev) => new Set([...prev].filter((id) => !gone.has(id))));
  }, []);

  const clear = useCallback(() => {
    setSelected(new Set());
    setPicking(null);
    lastToggledRef.current = null;
  }, []);

  const has = useCallback((assetId: string) => selected.has(assetId), [selected]);

  const toArray = useCallback(() => Array.from(selected), [selected]);

  return {
    selected,
    count: selected.size,
    isActive: selected.size > 0,
    toggle,
    pick,
    unpick,
    picking,
    setPicking,
    clear,
    has,
    toArray,
  };
}
