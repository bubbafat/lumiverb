import { ApiError } from "../api/client";

/** The web server's answer in Lumiverb's place: it isn't running, as for a few seconds while it's updated. One of
 * Lumiverb's own answers has a code. */
const isAway = (err: unknown) => err instanceof ApiError && !err.code && [502, 503, 504].includes(err.status);

/** Lumiverb's answer that there's no such thing, or not for this person. Any other failure only means it didn't load. */
export const isGone = (err: unknown) => err instanceof ApiError && err.status === 404;

/** Why something didn't load: Lumiverb wasn't reached, the server's reason, or what it answered when it gave none.
 * Said in place of "nothing here", which only an answer can say. */
export function loadFailure(what: string, err: unknown): string {
  // fetch rejects with a TypeError when no answer came back.
  if (err instanceof TypeError || isAway(err)) return "Couldn't reach Lumiverb.";
  if (err instanceof ApiError) {
    const reason = err.message.trim();
    return reason ? `Couldn't load ${what}: ${reason}` : `Couldn't load ${what}: the server answered ${err.status}.`;
  }
  return `Couldn't load ${what}.`;
}
