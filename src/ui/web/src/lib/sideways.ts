import { useEffect, useState } from "react";

/** A phone held sideways: the `sideways:` variant in index.css. Keep the two in step. */
export const SIDEWAYS = "(orientation: landscape) and (max-height: 500px) and (pointer: coarse)";

function matches(query: string): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia(query).matches;
}

/** Whether the screen is a phone held sideways, now and as it turns. */
export function useSideways(): boolean {
  const [sideways, setSideways] = useState(() => matches(SIDEWAYS));
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const query = window.matchMedia(SIDEWAYS);
    const changed = () => setSideways(query.matches);
    changed();
    query.addEventListener("change", changed);
    return () => query.removeEventListener("change", changed);
  }, []);
  return sideways;
}
