import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { getFilteredFacets } from "../../api/client";
import type { FacetsResponse } from "../../api/types";
import { IncompleteFiles } from "./IncompleteFiles";

vi.mock("../../api/client", () => ({ getFilteredFacets: vi.fn() }));

afterEach(cleanup);

function show(cut_off_count: number | undefined) {
  vi.mocked(getFilteredFacets).mockResolvedValue({ cut_off_count } as FacetsResponse);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}><MemoryRouter><IncompleteFiles /></MemoryRouter></QueryClientProvider>);
}

describe("IncompleteFiles", () => {
  it.each([[1, "1 file is incomplete."], [1200, "1,200 files are incomplete."]])("%i", async (count, says) => {
    show(count);
    expect(await screen.findByText(says)).toBeTruthy();
    expect(screen.getByRole("link", { name: "View: incomplete files" }).getAttribute("href"))
      .toBe("/browse?f=cut_off:yes");
    expect(screen.getByRole("link", { name: "Help: incomplete files" }).getAttribute("href"))
      .toContain("#incomplete-files");
  });

  it.each([0, undefined])("says nothing when there are none (%s)", async (count) => {
    const { container } = show(count);
    await waitFor(() => expect(getFilteredFacets).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});
