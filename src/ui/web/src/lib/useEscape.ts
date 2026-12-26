import { useEffect } from "react";

/** Escape closes a box, and only it: heard before the page under it (the viewer closes on Escape too, and would find
 * the box gone already). Not while a word is half typed: Escape drops that. */
export function useEscape(onClose: () => void): void {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.isComposing) return;
      e.stopPropagation();
      onClose();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
}
