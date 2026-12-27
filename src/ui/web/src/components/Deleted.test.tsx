import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";
import { ApiError } from "../api/client";
import { Deleted, UNDO_SECONDS } from "./Deleted";

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const pass = (seconds: number) => act(() => vi.advanceTimersByTimeAsync(seconds * 1000));
const undoButton = () => screen.getByRole("button", { name: "Undo" }) as HTMLButtonElement;

function offer(props: Partial<Parameters<typeof Deleted>[0]> = {}) {
  const onUndo = vi.fn(async () => {});
  const onDone = vi.fn();
  render(<Deleted onUndo={onUndo} onDone={onDone} {...props} />);
  return { onUndo, onDone };
}

describe("Deleted", () => {
  it("says so, offers Undo, and goes after its seconds", async () => {
    const { onDone, onUndo } = offer();
    expect(screen.getByRole("status").textContent).toBe("Deleted.");
    expect(undoButton()).toBeTruthy();
    await pass(UNDO_SECONDS - 1);
    expect(onDone).not.toHaveBeenCalled();
    await pass(1);
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(onUndo).not.toHaveBeenCalled();
  });

  it("is a status that's there before it says anything, so a screen reader announces it", () => {
    // As first drawn, before anything ran: the status, empty.
    const first = renderToStaticMarkup(<Deleted onUndo={async () => {}} onDone={() => {}} />);
    expect(first).toContain('role="status"');
    expect(first).not.toContain("Deleted.");
    offer();
    expect(screen.getByRole("status").textContent).toBe("Deleted.");
  });

  it("can be dismissed, which puts nothing back", () => {
    const { onDone, onUndo } = offer();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(onUndo).not.toHaveBeenCalled();
  });

  it("says the word of the button that took it away", () => {
    offer({ said: "Removed." });
    expect(screen.getByRole("status").textContent).toBe("Removed.");
  });

  it("puts it back once, however often Undo is pressed, and is over", async () => {
    let finish!: () => void;
    const onUndo = vi.fn(() => new Promise<void>((r) => { finish = r; }));
    const { onDone } = offer({ onUndo });
    fireEvent.click(undoButton());
    // Still a button the keyboard can stay on (a disabled one drops the focus), which does nothing more.
    const working = screen.getByRole("button", { name: "Putting it back…" }) as HTMLButtonElement;
    expect(working.disabled).toBe(false);
    expect(working.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(working);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onUndo).toHaveBeenCalledTimes(1);
    expect(onDone).not.toHaveBeenCalled();
    // While it's on its way the offer doesn't run out.
    await pass(UNDO_SECONDS * 2);
    expect(onDone).not.toHaveBeenCalled();
    await act(async () => finish());
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("waits while the pointer is on it", async () => {
    const { onDone } = offer();
    fireEvent.mouseEnter(screen.getByRole("status").parentElement!);
    await pass(UNDO_SECONDS * 3);
    expect(onDone).not.toHaveBeenCalled();
    fireEvent.mouseLeave(screen.getByRole("status").parentElement!);
    await pass(UNDO_SECONDS);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("waits while the keyboard is on Undo", async () => {
    const { onDone } = offer();
    fireEvent.keyDown(document.body, { key: "Tab" });
    act(() => undoButton().focus());
    await pass(UNDO_SECONDS * 3);
    expect(onDone).not.toHaveBeenCalled();
    act(() => undoButton().blur());
    await pass(UNDO_SECONDS);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("doesn't wait for a focus the mouse left behind", async () => {
    // A click on Delete leaves the focus there, and Undo takes it over: nobody is reading it with the keyboard.
    fireEvent.mouseDown(document.body);
    const { onDone } = offer({ takeFocus: true });
    expect(document.activeElement).toBe(undoButton());
    await pass(UNDO_SECONDS);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("stays and says why when it couldn't be put back, and can be tried again", async () => {
    const onUndo = vi.fn<() => Promise<void>>()
      .mockRejectedValueOnce(new ApiError(500, "The database didn't answer"))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new ApiError(502, ""))
      .mockResolvedValueOnce(undefined);
    const { onDone } = offer({ onUndo });
    act(() => undoButton().focus());
    await act(async () => fireEvent.click(undoButton()));
    expect(screen.getByRole("alert").textContent).toBe("Couldn't put it back: The database didn't answer");
    expect(document.activeElement).toBe(undoButton());  // still where the keyboard was, to try again
    // What was written is only here now: it doesn't run out.
    await pass(UNDO_SECONDS * 3);
    expect(onDone).not.toHaveBeenCalled();
    await act(async () => fireEvent.click(undoButton()));
    expect(screen.getByRole("alert").textContent).toBe("Couldn't reach Lumiverb, so it wasn't put back. Try again.");
    await act(async () => fireEvent.click(undoButton()));
    expect(screen.getByRole("alert").textContent).toBe("Couldn't put it back: the server answered 502. Try again.");
    await act(async () => fireEvent.click(undoButton()));
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("takes the focus when the button that deleted had it, and says what Undo is for", () => {
    offer({ takeFocus: true });
    expect(document.activeElement).toBe(undoButton());
    const said = document.getElementById(undoButton().getAttribute("aria-describedby")!);
    expect(said?.textContent).toBe("Deleted.");
  });

  it("leaves the focus alone otherwise", () => {
    offer();
    expect(document.activeElement).toBe(document.body);
  });

  it("doesn't take a key still held from the press that deleted for a press of Undo", () => {
    offer({ takeFocus: true });
    // fireEvent says whether the key was left to do its own thing (press the button).
    expect(fireEvent.keyDown(undoButton(), { key: "Enter", repeat: true })).toBe(false);
    expect(fireEvent.keyDown(undoButton(), { key: "Enter" })).toBe(true);
  });

  it("isn't put off by its page drawing again", async () => {
    const onUndo = vi.fn(async () => {});
    const onDone = vi.fn();
    const { rerender } = render(<Deleted onUndo={onUndo} onDone={() => onDone()} />);
    for (let second = 1; second < UNDO_SECONDS; second++) {
      await pass(1);
      rerender(<Deleted onUndo={onUndo} onDone={() => onDone()} />);
    }
    await pass(1);
    expect(onDone).toHaveBeenCalledTimes(1);
  });
});
