import { useEffect, useRef, useState } from "react";

/** What Remove just took away, for its Undo (components/Deleted), and whether Undo takes the focus. */
export interface Removed<T> {
  was: T;
  takeFocus: boolean;
}

/**
 * Holds what a person wrote for the few seconds its Undo is offered.
 *
 * `theirs` says whether what's there now is a person's. Once it has been seen gone and a person's is there again
 * (someone else wrote one, or this person did in another tab), the offer is dropped: Undo would save over it.
 */
export function useRemoved<T>(theirs: boolean) {
  const [removed, setRemoved] = useState<Removed<T> | null>(null);
  const seenGone = useRef(false);
  useEffect(() => {
    if (!removed) seenGone.current = false;
    else if (!theirs) seenGone.current = true;
    else if (seenGone.current) setRemoved(null);
  }, [removed, theirs]);
  return [removed, setRemoved] as const;
}
