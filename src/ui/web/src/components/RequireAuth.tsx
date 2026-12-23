import { useEffect, type ReactElement } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { followOtherTabs, getApiKey } from "../api/client";

/** Whether someone is signed in; while they are, a sign-out or someone else's sign-in in another tab reloads this
 * one (followOtherTabs). */
function useFollowOtherTabs(): boolean {
  const signedIn = getApiKey() !== "";
  useEffect(() => (signedIn ? followOtherTabs() : undefined), [signedIn]);
  return signedIn;
}

/** A page shown signed in or not (a public library's browse page): it follows other tabs while someone is. */
export function FollowOtherTabs({ children }: { children: ReactElement }) {
  useFollowOtherTabs();
  return children;
}

/** A page that needs signing in: sign-in first if nobody is, and it follows other tabs while shown. */
export default function RequireAuth({ children }: { children: ReactElement }) {
  const location = useLocation();
  if (!useFollowOtherTabs()) {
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
