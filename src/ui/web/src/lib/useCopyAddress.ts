import { useRef, useState } from "react";
import { copyText, selectText } from "./copyText";

/** Copy an address to send. Where this browser won't copy, `byHand` is true: what `shown` is on is selected, to copy
 * by hand (COPY_BY_HAND says how). */
export function useCopyAddress(address: string) {
  const [copied, setCopied] = useState<"copied" | "select" | null>(null);
  const shown = useRef<HTMLSpanElement>(null);
  const copy = async () => {
    if (await copyText(address)) {
      setCopied("copied");
    } else {
      setCopied("select");
      requestAnimationFrame(() => selectText(shown.current));
    }
  };
  return { copy, shown, copied: copied === "copied", byHand: copied === "select" };
}

export const COPY_BY_HAND = "Press ⌘C (Ctrl+C) to copy";
