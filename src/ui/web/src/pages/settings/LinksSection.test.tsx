import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api/client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../api/client")>();
  return { ...real, listLinks: vi.fn(), endLink: vi.fn() };
});

import { ApiError, endLink, listLinks, type LinkItem } from "../../api/client";
import { shortDate } from "../../lib/format";
import LinksSection from "./LinksSection";

const list = vi.mocked(listLinks);
const end = vi.mocked(endLink);
const link = (over: Partial<LinkItem>) => ({
  name: "me", kind: "asset", asset_id: "ast_1", library_id: "lib_1", project_id: null, public_page: false,
  title: "a.jpg", mine: true, made_by: null, created_at: "2026-12-25T12:00:00Z", ...over,
}) as LinkItem;

beforeEach(() => {
  list.mockReset().mockResolvedValue({ items: [
    link({}), link({ name: "gone", title: null }), link({ name: "trip", title: "Trip", mine: false, made_by: "ana@example.com" }),
    link({ name: "old", mine: false }),
  ] });
  end.mockReset().mockResolvedValue(undefined);
});
afterEach(cleanup);

function page() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><LinksSection /></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Settings › Links", () => {
  it("lists each name, what it opens, who made it and when", async () => {
    const day = shortDate(new Date("2026-12-25T12:00:00Z"));
    page();
    expect((await screen.findByRole("link", { name: "me" })).getAttribute("href")).toBe("/media/me");
    const rows = screen.getAllByRole("listitem").map((row) => row.textContent);
    expect(rows[0]).toContain(`Opens a.jpg · made on ${day}`);
    expect(rows[1]).toContain("Opens nothing you can see");
    expect(rows[2]).toContain(`Opens Trip · made by ana@example.com on ${day}`);
    expect(rows[3]).toContain(`made by someone no longer here on ${day}`);
  });

  it("ends a link once it's confirmed", async () => {
    page();
    fireEvent.click(await screen.findByRole("button", { name: "End link: me" }));
    expect(end).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "End link: me" }));
    list.mockResolvedValue({ items: [] });
    fireEvent.click(screen.getByRole("button", { name: "End link" }));
    expect(await screen.findByText(/No links yet/)).toBeTruthy();
    expect(end).toHaveBeenCalledExactlyOnceWith("me");
  });

  it("says why one couldn't be ended", async () => {
    end.mockRejectedValue(new ApiError(404, "Link not found"));
    page();
    fireEvent.click(await screen.findByRole("button", { name: "End link: me" }));
    fireEvent.click(screen.getByRole("button", { name: "End link" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("Link not found"));
  });
});
