import { useCallback, useEffect, useMemo, useRef } from "react";
import type { SetURLSearchParams } from "react-router-dom";
import type { SearchWrite } from "../components/FilterBar";
import { fromOldAddress } from "./oldBrowseAddress";
import type { LeafFilter } from "./queryFilter";
import { useSearchParamsBatched } from "./useSearchParamsBatched";

export interface BrowseAddress {
  /** The address itself, for what else a page keeps in it (the open photo, a library's folder). */
  params: URLSearchParams;
  setParams: SetURLSearchParams;
  /** Its filters, in order. The same array until they change. */
  filters: LeafFilter[];
  sort: string;
  direction: "asc" | "desc";
  /** One filter of a type at a time; null takes it off. */
  setFilter: (type: string, value: string | null, how?: SearchWrite) => void;
  setSort: (sort: string, direction: "asc" | "desc") => void;
  /** Everything off: filters, sort and folder. */
  clear: () => void;
}

/**
 * What a browse page's address asks for (?f=type:value&f=...&sort=...&dir=...), and what changes it.
 *
 * Once in a page, which hands it on: changes made in one click are written together (useSearchParamsBatched), and two
 * of these would each write their own.
 */
export function useBrowseAddress(): BrowseAddress {
  const [asWritten, setParams] = useSearchParamsBatched();
  // An old address is read as today's at once, and replaced by it.
  const today = useMemo(() => fromOldAddress(asWritten), [asWritten]);
  const params = today ?? asWritten;

  const set = useRef(setParams);
  set.current = setParams;
  useEffect(() => {
    if (today) set.current(today, { replace: true });
  }, [today]);

  // By what it says, not by the object: the filters stay the same array while something else in the address changes.
  const raw = params.getAll("f").join("\0");
  const filters = useMemo(
    () => raw.split("\0").flatMap((f) => {
      const colon = f.indexOf(":");
      return colon > 0 ? [{ type: f.slice(0, colon), value: f.slice(colon + 1) }] : [];
    }),
    [raw],
  );

  const setFilter = useCallback<BrowseAddress["setFilter"]>((type, value, how) => {
    set.current((prev) => {
      const next = new URLSearchParams(prev);
      const others = next.getAll("f").filter((f) => !f.startsWith(`${type}:`));
      next.delete("f");
      for (const f of others) next.append("f", f);
      if (value) next.append("f", `${type}:${value}`);
      return next;
    }, how);
  }, []);

  const setSort = useCallback<BrowseAddress["setSort"]>((sort, direction) => {
    set.current((prev) => {
      const next = new URLSearchParams(prev);
      if (sort && sort !== "taken_at") next.set("sort", sort);
      else next.delete("sort");
      if (direction !== "desc") next.set("dir", direction);
      else next.delete("dir");
      return next;
    });
  }, []);

  const clear = useCallback(() => set.current(new URLSearchParams()), []);

  return {
    params,
    setParams,
    filters,
    sort: params.get("sort") ?? "taken_at",
    direction: params.get("dir") === "asc" ? "asc" : "desc",
    setFilter,
    setSort,
    clear,
  };
}
