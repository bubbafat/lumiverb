import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

/**
 * The one-time token a reset or invite link carries. After `#` first (`#token=…`): a browser never sends that part,
 * so it reaches no server's log, and no request's Referer. Then the query (`?token=…`), as links made before did.
 */
export function tokenFrom(hash: string, search: string): string {
  return new URLSearchParams(hash.replace(/^#/, "")).get("token") || new URLSearchParams(search).get("token") || "";
}

function carriesToken(hash: string, search: string): boolean {
  return new URLSearchParams(hash.replace(/^#/, "")).has("token") || new URLSearchParams(search).has("token");
}

/**
 * The link's token, kept once read, until a link pasted in brings another. The address is then cleared through the
 * router, so the token isn't left in the address bar, in history, or in the router's own location. An address without
 * one is left alone.
 */
export function useLinkToken(): string {
  const { pathname, hash, search } = useLocation();
  const navigate = useNavigate();
  const [token, setToken] = useState(() => tokenFrom(hash, search));
  // A link pasted in while its page is open changes only the part after #, so the page stays: its token is read here.
  const found = tokenFrom(hash, search);
  if (found && found !== token) setToken(found);
  useEffect(() => {
    if (carriesToken(hash, search)) navigate(pathname, { replace: true });
  }, [pathname, hash, search, navigate]);
  return token;
}
