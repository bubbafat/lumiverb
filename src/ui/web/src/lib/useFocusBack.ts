import { useEffect, useState } from "react";

/** As this closes, the focus goes back to what had it before it opened, if that's still there. */
export function useFocusBack(): void {
  const [before] = useState(() => document.activeElement);  // while rendering: a field in here may take the focus next
  useEffect(() => () => {
    if (before instanceof HTMLElement && before.isConnected) before.focus({ preventScroll: true });
  }, [before]);
}
