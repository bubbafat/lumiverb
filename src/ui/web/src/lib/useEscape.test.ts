import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, renderHook } from "@testing-library/react";
import { useEscape } from "./useEscape";

afterEach(cleanup);

it("closes the box, and the page under it hears no Escape until it's gone", () => {
  const under = vi.fn();
  window.addEventListener("keydown", under);
  const onClose = vi.fn();
  const { unmount } = renderHook(() => useEscape(onClose));
  fireEvent.keyDown(document.body, { key: "a" });
  expect(under).toHaveBeenCalledTimes(1);
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(under).toHaveBeenCalledTimes(1);
  unmount();
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(under).toHaveBeenCalledTimes(2);
  window.removeEventListener("keydown", under);
});
