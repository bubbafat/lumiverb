import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { useClipActions } from "./useClipActions";
import { MOST_AT_ONCE, useRatings } from "./useRatings";

const api = vi.hoisted(() => ({
  lookupRatings: vi.fn(),
  rateAsset: vi.fn(),
  batchRateAssets: vi.fn(),
  getTenantSettings: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  ...api,
}));

const IDS = ["a1", "a2", "a3"];

/** A page's use: useClipActions' notice says what failed. */
function Harness() {
  const actions = useClipActions();
  const { ratingsMap, rate, rateSelection } = useRatings(IDS, true, actions.fail);
  return (
    <div>
      <p data-testid="stars">{String(ratingsMap.a1?.stars ?? "none")}</p>
      <button type="button" onClick={() => void rate("a1", { stars: 2 })}>two</button>
      <button type="button" onClick={() => void rate("a1", { stars: 4 })}>four</button>
      <button type="button" onClick={() => void rateSelection(IDS, { favorite: true })}>favorite all</button>
      <button type="button" onClick={() => void rateSelection(IDS, { stars: 5 })}>five for all</button>
      {actions.ui}
    </div>
  );
}

function renderHarness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <Harness />
    </QueryClientProvider>,
  );
}

const stars = () => screen.getByTestId("stars").textContent;

beforeEach(() => {
  api.getTenantSettings.mockResolvedValue({ trash_days: 30 });
  api.lookupRatings.mockResolvedValue({ ratings: { a1: { favorite: false, stars: 1, color: null } } });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("useRatings", () => {
  it("shows a rating at once and keeps it once saved, saying nothing", async () => {
    api.rateAsset.mockResolvedValue({});
    renderHarness();
    await waitFor(() => expect(stars()).toBe("1"));
    fireEvent.click(screen.getByRole("button", { name: "two" }));
    await waitFor(() => expect(stars()).toBe("2"));
    expect(api.rateAsset).toHaveBeenCalledWith("a1", { stars: 2 });
    await new Promise((r) => setTimeout(r, 10));
    expect(stars()).toBe("2");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("puts a rating that wasn't saved back and says so, even when the server can't be reached at all", async () => {
    // A phone's browser drops the request; asking the server again would fail too.
    api.rateAsset.mockRejectedValue(new TypeError("Load failed"));
    renderHarness();
    await waitFor(() => expect(stars()).toBe("1"));
    api.lookupRatings.mockRejectedValue(new TypeError("Load failed"));
    fireEvent.click(screen.getByRole("button", { name: "two" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't save the rating: Load failed");
    await waitFor(() => expect(stars()).toBe("1"));
  });

  it("never undoes a later rating of the clip when an earlier one fails", async () => {
    let refuse!: (err: unknown) => void;
    api.rateAsset
      .mockReturnValueOnce(new Promise((_, reject) => { refuse = reject; }))
      .mockResolvedValueOnce({});
    renderHarness();
    await waitFor(() => expect(stars()).toBe("1"));
    fireEvent.click(screen.getByRole("button", { name: "two" }));
    fireEvent.click(screen.getByRole("button", { name: "four" }));
    await waitFor(() => expect(stars()).toBe("4"));
    refuse(new ApiError(503, "The server is busy."));
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't save the rating: The server is busy.");
    await new Promise((r) => setTimeout(r, 10));
    expect(stars()).toBe("4");
  });

  it("says when rating a selection fails, and how many clips it was", async () => {
    api.batchRateAssets.mockRejectedValue(new TypeError("Load failed"));
    renderHarness();
    fireEvent.click(screen.getByRole("button", { name: "favorite all" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't rate 3 clips: Load failed");
    expect(api.batchRateAssets).toHaveBeenCalledWith(IDS, { favorite: true });
  });

  it("shows a selection's new rating once it's saved, without asking for any again", async () => {
    api.batchRateAssets.mockResolvedValue({ updated: 3 });
    renderHarness();
    await waitFor(() => expect(stars()).toBe("1"));
    fireEvent.click(screen.getByRole("button", { name: "five for all" }));
    await waitFor(() => expect(stars()).toBe("5"));
    expect(api.lookupRatings).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

const ids = (n: number, from = 1) => Array.from({ length: n }, (_, i) => `a${from + i}`);
const LOVED = { favorite: true, stars: 0, color: null };
const UNRATED = { favorite: false, stars: 0, color: null };
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });

/** An answer that comes when it's told to. */
function later<T>() {
  let give!: (value: T) => void;
  let refuse!: (err: unknown) => void;
  const answer = new Promise<T>((yes, no) => { give = yes; refuse = no; });
  return { answer, give, refuse };
}

describe("useRatings, as more clips are shown", () => {
  let client: QueryClient;
  let loved: Set<string>; // what the server has
  const fail = vi.fn();
  const asked = () => api.lookupRatings.mock.calls.map(([of]) => of as string[]);

  beforeEach(() => {
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    loved = new Set(["a1", "a501"]);
    api.lookupRatings.mockImplementation(async (of: string[]) => ({
      ratings: Object.fromEntries(of.filter((id) => loved.has(id)).map((id) => [id, LOVED])),
    }));
    api.rateAsset.mockResolvedValue({});
    api.batchRateAssets.mockResolvedValue({});
  });

  /** A page showing these clips; every map it was drawn with. */
  function show(first: string[]) {
    const drawn: ReturnType<typeof useRatings>["ratingsMap"][] = [];
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const view = renderHook(({ clips }: { clips: string[] }) => {
      const ratings = useRatings(clips, true, fail);
      drawn.push(ratings.ratingsMap);
      return ratings;
    }, { wrapper, initialProps: { clips: first } });
    return { ...view, drawn, map: () => view.result.current.ratingsMap };
  }

  it("knows the 501st clip's rating too, and puts it back when a change to it isn't saved", async () => {
    const page = show(ids(600));
    await waitFor(() => expect(page.map().a501).toEqual(LOVED));
    api.rateAsset.mockRejectedValue(new TypeError("Load failed"));
    await act(() => page.result.current.rate("a501", { favorite: false }));
    await settle();
    expect(fail).toHaveBeenCalledWith("save the rating", expect.anything());
    expect(page.map().a501).toEqual(LOVED);
  });

  it("asks for no more at once than the server takes", async () => {
    const page = show(ids(MOST_AT_ONCE + 1));
    await waitFor(() => expect(page.map()[`a${MOST_AT_ONCE + 1}`]).toEqual(UNRATED));
    expect(asked().map((of) => of.length)).toEqual([MOST_AT_ONCE, 1]);
  });

  it("asks only about the clips added, and the others keep their ratings meanwhile", async () => {
    const page = show(ids(100));
    await waitFor(() => expect(page.map().a1).toEqual(LOVED));
    page.drawn.length = 0;
    page.rerender({ clips: ids(600) });
    await waitFor(() => expect(page.map().a501).toEqual(LOVED));
    expect(asked().map((of) => [of[0], of.length])).toEqual([["a1", 100], ["a101", 500]]);
    expect(page.drawn.every((map) => map.a1?.favorite)).toBe(true);
  });

  it("tells a clip it doesn't know yet from one that isn't rated", async () => {
    const lookup = later<{ ratings: object }>();
    api.lookupRatings.mockReturnValueOnce(lookup.answer);
    const page = show(["a2"]);
    await settle();
    expect(page.map().a2).toBeUndefined();
    lookup.give({ ratings: {} });
    await waitFor(() => expect(page.map().a2).toEqual(UNRATED));
  });

  it("asks about them all again when refreshed, in one go, still showing them", async () => {
    const page = show(ids(2));
    await waitFor(() => expect(page.map().a1).toEqual(LOVED));
    page.rerender({ clips: ids(4) });
    await waitFor(() => expect(page.map().a4).toEqual(UNRATED));
    loved = new Set(["a4"]); // rated on the phone meanwhile
    page.drawn.length = 0;
    await act(() => client.invalidateQueries());
    await waitFor(() => expect(page.map().a4).toEqual(LOVED));
    expect(page.map().a1).toEqual(UNRATED);
    expect(asked().slice(-1)[0]).toEqual(ids(4));
    expect(page.drawn.every((map) => map.a1 && map.a4)).toBe(true);
  });

  it.each(["before", "after"])("keeps a rating over an older answer that comes %s it's saved", async (when) => {
    const page = show(ids(2));
    await waitFor(() => expect(page.map().a1).toEqual(LOVED));
    const old = later<{ ratings: object }>();
    const save = later<object>();
    api.lookupRatings.mockReturnValueOnce(old.answer);
    api.rateAsset.mockReturnValueOnce(save.answer);
    // Refreshed and un-hearted at about the same time, the refresh asked for while it's being saved in one case.
    if (when === "after") void client.invalidateQueries();
    let saved!: Promise<void>;
    act(() => { saved = page.result.current.rate("a1", { favorite: false }); });
    if (when === "before") void client.invalidateQueries();
    await settle();
    const steps = [() => old.give({ ratings: { a1: LOVED, a2: LOVED } }), () => save.give({})];
    for (const step of when === "before" ? steps : steps.reverse()) {
      step();
      await settle();
      expect(page.map().a1).toEqual(UNRATED);
    }
    await act(() => saved);
    expect(page.map().a2).toEqual(LOVED); // the rest of the answer counts
  });

  it("asks again about a clip rated in a selection before its own rating was known", async () => {
    const old = later<{ ratings: object }>();
    api.lookupRatings.mockReturnValueOnce(old.answer);
    const page = show(["a2"]);
    await settle();
    await act(() => page.result.current.rateSelection(["a2"], { favorite: true }));
    loved.add("a2");
    old.give({ ratings: {} }); // from before the selection was rated
    await waitFor(() => expect(page.map().a2).toEqual(LOVED));
    expect(asked()).toEqual([["a2"], ["a2"]]);
  });

  it("asks again, with the next clips shown, about those it couldn't", async () => {
    const page = show(["a2"]);
    await waitFor(() => expect(page.map().a2).toEqual(UNRATED));
    api.lookupRatings.mockRejectedValueOnce(new TypeError("Load failed"));
    page.rerender({ clips: ["a2", "a1"] });
    await settle();
    expect(page.map().a1).toBeUndefined();
    expect(asked()).toHaveLength(2); // not over and over
    page.rerender({ clips: ["a2", "a1", "a3"] });
    await waitFor(() => expect(page.map().a1).toEqual(LOVED));
    expect(asked().slice(-1)[0]).toEqual(["a1", "a3"]);
  });

  it("keeps a rating over the answer to a refresh the page before had asked for", async () => {
    const left = show(ids(2));
    await waitFor(() => expect(left.map().a1).toEqual(LOVED));
    const old = later<{ ratings: object }>();
    api.lookupRatings.mockReturnValueOnce(old.answer);
    void client.invalidateQueries();
    left.unmount();
    const page = show(ids(2));
    await act(() => page.result.current.rate("a1", { favorite: false }));
    old.give({ ratings: { a1: LOVED, a2: LOVED } });
    await waitFor(() => expect(page.map().a2).toEqual(LOVED));
    expect(page.map().a1).toEqual(UNRATED);
  });

  it("keeps a selection's rating when one clip's, sent before it, turns out not to be saved", async () => {
    const page = show(ids(2));
    await waitFor(() => expect(page.map().a2).toEqual(UNRATED));
    const save = later<object>();
    api.rateAsset.mockReturnValueOnce(save.answer);
    let saved!: Promise<void>;
    act(() => { saved = page.result.current.rate("a2", { color: "red" }); });
    await act(() => page.result.current.rateSelection(ids(2), { stars: 5 }));
    save.refuse(new TypeError("Load failed"));
    await act(() => saved);
    await settle();
    expect(page.map().a2.stars).toBe(5);
    expect(fail).toHaveBeenCalledWith("save the rating", expect.anything());
    // And a refresh still counts for it.
    loved.add("a2");
    await act(() => client.invalidateQueries());
    await waitFor(() => expect(page.map().a2).toEqual(LOVED));
  });

  it("isn't undone by the answer of a page that was left", async () => {
    const left = show(["a2"]);
    await waitFor(() => expect(left.map().a2).toEqual(UNRATED));
    const slow = later<{ ratings: object }>();
    api.lookupRatings.mockReturnValueOnce(slow.answer);
    left.rerender({ clips: ["a2", "a3"] });
    await settle();
    left.unmount();
    const page = show(["a1"]);
    await waitFor(() => expect(page.map().a1).toEqual(LOVED));
    slow.give({ ratings: {} });
    await settle();
    expect(page.map().a1).toEqual(LOVED);
  });
});
