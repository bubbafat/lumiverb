import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";

vi.mock("../api/client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api/client")>();
  return { ...real, openLink: vi.fn() };
});

import { ApiError, openLink, type LinkOpens } from "../api/client";
import NamedLinkPage from "./NamedLinkPage";

const look = vi.mocked(openLink);
beforeEach(() => {
  look.mockReset();
});
afterEach(cleanup);

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

function follow(name = "me") {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retryDelay: 1 } } })}>
      <MemoryRouter initialEntries={[`/media/${name}`]}>
        <Where />
        <Routes>
          <Route path="/media/:name" element={<NamedLinkPage />} />
          <Route path="*" element={null} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
const where = () => screen.getByTestId("where").textContent;

describe("/media/<name>", () => {
  it("goes on to what the name opens", async () => {
    look.mockResolvedValue({ name: "me", kind: "asset", asset_id: "ast_1", library_id: "lib_1", project_id: null,
      public_page: false } as LinkOpens);
    follow();
    await waitFor(() => expect(where()).toBe("/libraries/lib_1/browse?asset=ast_1"));
    expect(look).toHaveBeenCalledWith("me");
  });

  it("asks someone signed out to sign in, and comes back", async () => {
    look.mockRejectedValue(new ApiError(401, "Unauthorized"));
    follow();
    await waitFor(() => expect(where()).toBe("/login?next=%2Fmedia%2Fme"));
    expect(look).toHaveBeenCalledTimes(1);
  });

  it("says when it opens nothing they can see, with help", async () => {
    look.mockRejectedValue(new ApiError(404, "This link doesn't open anything you can see."));
    follow();
    expect((await screen.findByRole("alert")).textContent).toBe("This link doesn't open anything you can see.");
    expect(screen.getByRole("link", { name: "Help" }).getAttribute("href")).toContain("#named-links");
    expect(where()).toBe("/media/me");
  });

  it("offers another try when the server can't be reached", async () => {
    look.mockRejectedValue(new TypeError("Load failed"));
    follow();
    expect(await screen.findByRole("button", { name: /try again|retry/i })).toBeTruthy();
    expect(where()).toBe("/media/me");
  });
});
