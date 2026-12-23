import { useEffect, type ReactElement } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { followOtherTabs, getApiKey } from "../api/client";

/** A page that needs signing in: sign-in first if nobody is, and while it's shown, a sign-out or a new sign-in in
 * another tab reloads this one (followOtherTabs). */
export default function RequireAuth({ children }: { children: ReactElement }) {
  const location = useLocation();
  const apiKey = getApiKey();
  const signedIn = apiKey !== "";
  useEffect(() => (signedIn ? followOtherTabs() : undefined), [signedIn]);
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
