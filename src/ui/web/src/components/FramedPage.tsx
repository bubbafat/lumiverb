import { Suspense } from "react";
import { Outlet, useLocation } from "react-router-dom";
import { ErrorBoundary } from "./ErrorBoundary";

/**
 * The page at this address. One that can't be drawn leaves the way to the others, and is tried again at the next step
 * (its key is new even to the same page). Read here, not in the frame: a filter or a search changes the address too,
 * and the frame needn't be drawn again for it.
 */
export function FramedPage() {
  const { key } = useLocation();
  return (
    <ErrorBoundary resetKey={key}>
      <Suspense>
        <Outlet />
      </Suspense>
    </ErrorBoundary>
  );
}
