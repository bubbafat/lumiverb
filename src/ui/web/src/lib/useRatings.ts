import { useCallback, useEffect, useMemo, useRef } from "react";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { batchRateAssets, lookupRatings, rateAsset } from "../api/client";
import type { AssetRating, RatingColor } from "../api/types";
import { clipCount } from "../components/ProjectUsageList";

export type RatingUpdate = { favorite?: boolean; stars?: number; color?: RatingColor | null };

/** The ratings known now, by clip: UNRATED for one that has none. A clip that isn't here isn't known yet. */
type Known = Record<string, AssetRating>;

const KEY = ["ratings"];
const NOTHING: Known = {};
const UNRATED: AssetRating = { favorite: false, stars: 0, color: null };
/** Clips asked about in one request: half of what the server takes (MAX_IDS, src/server/api/limits.py). */
export const MOST_AT_ONCE = 5_000;

/**
 * What was rated here, kept as long as the list of what's known: a page's question can be answered once the next
 * page is open. `at`: when each clip was last rated, counted, not timed, Infinity while it's being saved; an
 * answer asked for before that may be from before the rating, so it doesn't count for that clip. `latest`: each
 * clip's latest rating, by number; one that fails puts back what it replaced only when nothing has been rated since.
 */
type Rated = { count: number; at: Record<string, number>; latest: Record<string, number> };
const ratedIn = new WeakMap<QueryClient, Rated>();

function ratedHere(queryClient: QueryClient): Rated {
  let rated = ratedIn.get(queryClient);
  if (!rated) ratedIn.set(queryClient, (rated = { count: 0, at: {}, latest: {} }));
  return rated;
}

async function lookUp(ids: string[]): Promise<Known> {
  const found: Known = {};
  for (let i = 0; i < ids.length; i += MOST_AT_ONCE) {
    const some = ids.slice(i, i + MOST_AT_ONCE);
    const { ratings } = await lookupRatings(some);
    for (const id of some) found[id] = ratings[id] ?? UNRATED;
  }
  return found;
}

function changed(rating: AssetRating, update: RatingUpdate): AssetRating {
  return {
    favorite: update.favorite !== undefined ? update.favorite : rating.favorite,
    stars: update.stars !== undefined ? update.stars : rating.stars,
    color: update.color !== undefined ? update.color : rating.color,
  };
}

/**
 * The signed-in person's ratings of the clips shown, however many, and rating them: one clip shown at
 * once and put back if it isn't saved, or a selection. A rating that isn't saved says so through
 * `fail` (useClipActions' notice), never quietly.
 *
 * One list of what's known, by clip. As more clips are shown only those are asked about, so the ones
 * before keep theirs meanwhile; all are asked about again when the query is refreshed (the tab
 * returned to, everything invalidated). A clip with no entry in `ratingsMap` isn't known yet, which
 * isn't the same as unrated: offer to rate it once it is, or a tap could change it the wrong way.
 */
export function useRatings(
  assetIds: string[],
  enabled: boolean,
  fail: (what: string, err: unknown) => void,
) {
  const queryClient = useQueryClient();
  const rated = ratedHere(queryClient);
  const shown = useMemo(() => [...new Set(assetIds)], [assetIds]);
  const shownNow = useRef(shown);
  shownNow.current = shown;

  const ask = useCallback(async (ids: string[]): Promise<Known> => {
    const asked = rated.count;
    const answer = await lookUp(ids);
    const known = queryClient.getQueryData<Known>(KEY) ?? NOTHING;
    for (const id of ids) {
      if ((rated.at[id] ?? 0) <= asked) continue;
      if (id in known) answer[id] = known[id];
      else delete answer[id]; // not known yet, and this may be old: asked again
    }
    return answer;
  }, [queryClient, rated]);

  /** Change what's known, which is still as old as it was: a refresh is due when it was. */
  const update = useCallback((change: (known: Known) => Known) => {
    queryClient.setQueryData<Known>(KEY, (known) => change(known ?? NOTHING), {
      updatedAt: queryClient.getQueryState(KEY)?.dataUpdatedAt,
    });
  }, [queryClient]);

  const { data: known = NOTHING, isFetching } = useQuery({
    queryKey: KEY,
    queryFn: () => ask(shownNow.current),
    enabled: enabled && shown.length > 0,
    staleTime: 30_000,
  });

  // The page left behind: what it still asked about no longer counts (the next one keeps this list).
  const here = useRef(false);
  useEffect(() => {
    here.current = true;
    return () => { here.current = false; };
  }, []);

  // Clips shown since: asked about on their own, once what's being asked now is answered.
  const asking = useRef(new Set<string>());
  useEffect(() => {
    if (!enabled || isFetching) return;
    const added = shown.filter((id) => !(id in known) && !asking.current.has(id));
    if (added.length === 0) return;
    for (const id of added) asking.current.add(id);
    void ask(added)
      .then((answer) => {
        if (!here.current) return;
        update((before) => {
          // Those no longer shown go: shown again, they're asked about again.
          const both = { ...answer, ...before };
          return Object.fromEntries(shownNow.current.filter((id) => id in both).map((id) => [id, both[id]]));
        });
      })
      .catch(() => {}) // still not known: asked about again with the next clips shown, or a refresh
      .finally(() => { for (const id of added) asking.current.delete(id); });
  }, [shown, known, enabled, isFetching, ask, update]);

  const ratingsMap = enabled ? known : NOTHING;

  const rate = useCallback(
    async (assetId: string, change: RatingUpdate) => {
      const mine = (rated.latest[assetId] ?? 0) + 1;
      rated.latest[assetId] = mine;
      rated.at[assetId] = Infinity;
      const prev = queryClient.getQueryData<Known>(KEY)?.[assetId] ?? UNRATED;
      update((before) => ({ ...before, [assetId]: changed(prev, change) }));
      try {
        await rateAsset(assetId, change);
      } catch (err) {
        // Put back what it was, not asked of the server again: that could fail the same way and
        // leave this one shown.
        if (rated.latest[assetId] === mine) update((before) => ({ ...before, [assetId]: prev }));
        fail("save the rating", err);
      } finally {
        if (rated.latest[assetId] === mine) rated.at[assetId] = ++rated.count;
      }
    },
    [queryClient, rated, update, fail],
  );

  const rateSelection = useCallback(
    async (ids: string[], change: RatingUpdate) => {
      if (ids.length === 0) return;
      try {
        await batchRateAssets(ids, change);
      } catch (err) {
        fail(`rate ${clipCount(ids.length)}`, err);
        return;
      }
      rated.count += 1;
      for (const id of ids) {
        rated.at[id] = rated.count;
        rated.latest[id] = (rated.latest[id] ?? 0) + 1;
      }
      update((before) => {
        const after = { ...before };
        for (const id of ids) if (id in after) after[id] = changed(after[id], change);
        return after;
      });
    },
    [rated, update, fail],
  );

  return { ratingsMap, rate, rateSelection };
}
