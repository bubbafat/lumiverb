import type { KeyboardEvent } from "react";

/**
 * Enter meant as "submit", not the Enter that finishes composing a word
 * (Japanese, Chinese...). Most browsers mark that one isComposing; Safari
 * sends it with isComposing false and keyCode 229.
 */
export function isSubmitEnter(e: KeyboardEvent): boolean {
  return e.key === "Enter" && !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229;
}
