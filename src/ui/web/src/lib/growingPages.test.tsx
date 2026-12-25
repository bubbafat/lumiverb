import { describe, expect, it } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useInfiniteQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { growingPages, type PageAsked } from "./growingPages";

/** A list as the API pages it: what comes after a cursor, up to a limit. */
function server(count: number) {
  const list = Array.from({ length: count }, (_, i) => i);
  const asked: PageAsked[] = [];
  const page = async ({ after, limit }: PageAsked) => {
    asked.push({ after, limit });
    await new Promise((r) => setTimeout(r));  // as an answer from elsewhere comes: React Query draws on a timer
    const from = after === undefined ? 0 : list.indexOf(Number(after)) + 1;
    const items = list.slice(from, from + limit);
    return { items, next_cursor: from + limit < list.length ? String(items[items.length - 1]) : null };
  };
  return { list, asked, page };
}

function show(page: ReturnType<typeof server>["page"]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>);
  const hook = renderHook(() => useInfiniteQuery({
    queryKey: ["list"], queryFn: ({ pageParam }) => page(pageParam), ...growingPages(100) }), { wrapper });
  const now = () => hook.result.current;
  const items = () => now().data!.pages.flatMap((p) => p.items);
  /** Load the next page, and wait for it to show. */
  const more = async () => {
    const pages = now().data!.pages.length;
    await act(async () => { await now().fetchNextPage(); });
    await waitFor(() => expect(now().data!.pages.length).toBe(pages + 1));
  };
  return { client, now, items, more };
}

describe("growingPages", () => {
  it("doubles from a short first page to the API's most, and gets everything once", async () => {
    const { list, asked, page } = server(15_793);
    const { now, items, more } = show(page);
    await waitFor(() => expect(now().isSuccess).toBe(true));
    while (now().hasNextPage) await more();
    expect(asked.map((a) => a.limit).slice(0, 5)).toEqual([100, 200, 400, 500, 500]);
    expect(asked).toHaveLength(34);
    expect(items()).toEqual(list);
  });

  it("reads a changed list again with as many requests, each after the one before", async () => {
    const { list, asked, page } = server(2_000);
    const { client, now, items, more } = show(page);
    await waitFor(() => expect(now().isSuccess).toBe(true));
    for (let i = 0; i < 3; i++) await more();
    expect(items()).toEqual(list.slice(0, 1200));
    asked.length = 0;
    list.unshift(-3, -2, -1);  // three new at the top
    list.splice(list.indexOf(250), 1);  // and one gone
    await act(() => client.invalidateQueries({ queryKey: ["list"] }));
    expect(asked.map((a) => a.limit)).toEqual([100, 200, 400, 500]);
    await waitFor(() => expect(items()).toEqual(list.slice(0, 1200)));
    await more();
    expect(items()).toEqual(list.slice(0, 1700));
  });
});
