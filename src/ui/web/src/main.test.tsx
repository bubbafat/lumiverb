/** The app itself, put together as main.tsx does: a crash outside the pages' frame isn't a blank screen either. */
import { afterEach, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";

vi.mock("./pages/LoginPage", () => ({ default: () => { throw new Error("the sign-in page broke"); } }));

afterEach(() => {
  document.body.innerHTML = "";
  window.history.replaceState({}, "", "/");
  vi.restoreAllMocks();
});

it("says what happened when the sign-in page can't be drawn", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  document.body.innerHTML = '<div id="root"></div>';
  window.history.pushState({}, "", "/login");
  await import("./main");
  const said = await screen.findByRole("alert");
  expect(said.textContent).toContain("Something went wrong on this page");
  expect(said.textContent).toContain("the sign-in page broke");
});
