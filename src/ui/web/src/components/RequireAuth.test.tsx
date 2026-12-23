import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";

const stopFollowing = vi.fn();
vi.mock("../api/client", async (original) => ({
  ...(await original<typeof import("../api/client")>()),
  followOtherTabs: vi.fn(() => stopFollowing),
}));

import { followOtherTabs, setApiKey } from "../api/client";
import RequireAuth, { FollowOtherTabs } from "./RequireAuth";

function Where() {
  const location = useLocation();
  return <p data-testid="where">{location.pathname + location.search}</p>;
}

function renderAt(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/login" element={<Where />} />
        <Route path="*" element={<RequireAuth><p>Private page</p></RequireAuth>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.mocked(followOtherTabs).mockClear();
  stopFollowing.mockClear();
});

describe("RequireAuth", () => {
  it("shows the page to someone signed in, and follows other tabs while it's shown", () => {
    setApiKey("tok");
    const { unmount } = renderAt("/people");
    expect(screen.getByText("Private page")).toBeTruthy();
    expect(followOtherTabs).toHaveBeenCalled();
    expect(stopFollowing).not.toHaveBeenCalled();
    unmount();
    expect(stopFollowing).toHaveBeenCalled();
  });

  it("shows a page that needs no sign-in to anyone, following other tabs signed in or not", () => {
    const shown = () =>
      render(
        <MemoryRouter>
          <FollowOtherTabs>
            <p>Public library</p>
          </FollowOtherTabs>
        </MemoryRouter>,
      );
    for (const token of ["", "tok"]) {
      if (token) setApiKey(token);
      const { unmount } = shown();
      expect(screen.getByText("Public library")).toBeTruthy();
      expect(followOtherTabs).toHaveBeenCalledTimes(1);
      unmount();
      expect(stopFollowing).toHaveBeenCalledTimes(1);
      vi.mocked(followOtherTabs).mockClear();
      stopFollowing.mockClear();
    }
  });

  it("sends anyone else to sign in, following nothing", () => {
    renderAt("/people?x=1");
    expect(screen.getByTestId("where").textContent).toBe(`/login?next=${encodeURIComponent("/people?x=1")}`);
    expect(followOtherTabs).not.toHaveBeenCalled();
  });
});
