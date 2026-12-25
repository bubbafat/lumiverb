import { useCallback, useMemo, useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { queryAssets, type QueryResponse } from "../api/client";
import type { BrowseItem } from "../api/types";
import { BEST_MORE } from "./bestMatches";
import type { LeafFilter } from "./queryFilter";
import { queryClip } from "./queryClip";

export interface BestMatches {
  items: BrowseItem[];
  /** How many there are, shown or not. */
  total: number;
  /** Opened with More: all of its rows, not the first alone. */
  open: boolean;
  /** More are on their way. */
  loading: boolean;
  showMore: () => void;
}

/**
 * A search's best matches, as Google Photos shows a search: the first page's, then, opened (More), by relevance a page
 * at a time, as many as there are (lib/bestMatches.ts). None for a page that isn't a search.
 */
export function useBestMatches(filters: LeafFilter[], first: QueryResponse["best"]): BestMatches {
  const search = JSON.stringify(filters);
  const [openFor, setOpenFor] = useState<string | null>(null);
  const open = openFor === search;
  const { data, hasNextPage, isFetchingNextPage, fetchNextPage } = useInfiniteQuery({
    queryKey: ["best-matches", filters],
    queryFn: ({ pageParam }) => queryAssets(filters, { after: pageParam, limit: BEST_MORE }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => lastPage?.next_cursor ?? undefined,
    enabled: open && !!first,
  });
  const items = useMemo(() => {
    if (!first) return [];
    const opened = open ? data?.pages.flatMap((p) => p?.items ?? []) : undefined;
    const known = opened && opened.length >= first.items.length ? opened : first.items;
    return known.slice(0, first.total).map(queryClip);
  }, [first, open, data]);
  const showMore = useCallback(() => {
    if (!open) setOpenFor(search);
    else if (hasNextPage && !isFetchingNextPage) void fetchNextPage();
  }, [open, search, hasNextPage, isFetchingNextPage, fetchNextPage]);

  return { items, total: first?.total ?? 0, open, loading: isFetchingNextPage, showMore };
}
