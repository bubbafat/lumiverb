import { useEffect, type ReactElement } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { followOtherTabs, getApiKey } from "../api/client";

/** While shown, a sign-out, or a sign-in by anyone else, in another tab reloads this one (followOtherTabs). */
function useFollowOtherTabs(follow = true): void {
  useEffect(() => (follow ? followOtherTabs() : undefined), [follow]);
}

/** A page shown signed in or not (a public library or project): it follows other tabs, so it shows as whoever is
 * signed in there. */
export function FollowOtherTabs({ children }: { children: ReactElement }) {
  useFollowOtherTabs();
  return children;
}

/** A page that needs signing in: sign-in first if nobody is, and it follows other tabs while shown. */
export default function RequireAuth({ children }: { children: ReactElement }) {
  const location = useLocation();
  const signedIn = getApiKey() !== "";
  useFollowOtherTabs(signedIn);
  if (!signedIn) {
    return (
      <Navigate
        to={`/login?next=${encodeURIComponent(
          `${location.pathname}${location.search}`,
        )}`}
        replace
      />
    );
  }
  return children;
}
