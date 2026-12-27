import { useEffect, useId, useRef, useState } from "react";
import { ApiError } from "../api/client";

/** How long "Deleted. Undo" stays, in seconds. */
export const UNDO_SECONDS = 8;

// Everything it says, in one place.
const UNDO = "Undo";
const DISMISS = "Dismiss";
const UNDOING = "Putting it back…";
const NOT_REACHED = "Couldn't reach Lumiverb, so it wasn't put back. Try again.";
const notPutBack = (reason: string) => `Couldn't put it back: ${reason}`;

function failure(err: unknown): string {
  // fetch rejects with a TypeError when no answer came back.
  if (err instanceof TypeError) return NOT_REACHED;
  if (err instanceof ApiError && !err.message.trim()) return notPutBack(`the server answered ${err.status}. Try again.`);
  return notPutBack(err instanceof Error ? err.message : String(err));
}

/** Whether the focus came by the keyboard. A click's focus doesn't hold the offer open: the pointer on it does. */
function byKeyboard(el: Element): boolean {
  try {
    return el.matches(":focus-visible");
  } catch {
    return true; // a browser that doesn't know the word
  }
}

interface Props {
  /** What's said: the word of the button that took it away ("Deleted." after Delete, "Removed." after Remove). */
  said?: string;
  /** Puts back what a person wrote, with the save its editor makes. */
  onUndo: () => Promise<unknown>;
  /** The offer is over: its time ran out, it's put back, or it was dismissed. */
  onDone: () => void;
  /** The button that took it away was pressed with the keyboard (lib/pressedByKeyboard) and is gone with it: Undo
   * takes the focus, so the keyboard isn't left nowhere. */
  takeFocus?: boolean;
  className?: string;
}

/**
 * In place of something a person wrote, for a few seconds after one click took it away: "Deleted. Undo". The server
 * keeps no earlier copy, so this is the way back.
 *
 * It lasts as long as the notice at the foot of a page does (lib/useNotice), but waits while the pointer is on it or
 * the keyboard is on Undo, and stays when putting it back failed: what was written is only here by then. Dismiss ends
 * it.
 */
export function Deleted({ said = "Deleted.", onUndo, onDone, takeFocus = false, className = "" }: Props) {
  // Said a moment after it's on the page: a screen reader announces what changes in a status, not one that arrives
  // already saying it.
  const [told, setTold] = useState(false);
  useEffect(() => setTold(true), []);
  // One at a time, without disabling Undo: a disabled button drops the keyboard's focus.
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  // Being read: the pointer is on it, or Undo was reached with the keyboard.
  const [over, setOver] = useState(false);
  const [focused, setFocused] = useState(false);
  const held = over || focused;
  const button = useRef<HTMLButtonElement>(null);
  const saidId = useId();
  const done = useRef(onDone);
  done.current = onDone;

  useEffect(() => {
    if (told && takeFocus) button.current?.focus({ preventScroll: true });
  }, [told, takeFocus]);

  useEffect(() => {
    if (busy || held || error) return;
    const timer = window.setTimeout(() => done.current(), UNDO_SECONDS * 1000);
    return () => window.clearTimeout(timer);
  }, [busy, held, error]);

  const undo = async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      await onUndo();
      done.current();
    } catch (err) {
      setError(failure(err));
      busyRef.current = false;
      setBusy(false);
    }
  };

  return (
    <div
      className={`text-xs text-gray-400 ${className}`}
      onMouseEnter={() => setOver(true)}
      onMouseLeave={() => setOver(false)}
      onFocus={(e) => setFocused(byKeyboard(e.target))}
      onBlur={() => setFocused(false)}
    >
      <span role="status" id={saidId}>{told ? said : ""}</span>{" "}
      <button
        ref={button}
        type="button"
        className="text-indigo-400 underline hover:text-indigo-300 aria-disabled:opacity-50"
        aria-describedby={saidId}
        aria-disabled={busy}
        onClick={undo}
        // A key still held from the press that deleted isn't a press of Undo.
        onKeyDown={(e) => {
          if (e.repeat) e.preventDefault();
        }}
      >
        {busy ? UNDOING : UNDO}
      </button>
      <button
        type="button"
        className="ml-1 rounded-sm px-1 text-gray-500 hover:text-gray-300 aria-disabled:opacity-50"
        aria-label={DISMISS}
        aria-disabled={busy}
        onClick={() => {
          if (!busyRef.current) done.current();
        }}
      >
        ×
      </button>
      {error && <p role="alert" className="mt-1 text-red-400">{error}</p>}
    </div>
  );
}
