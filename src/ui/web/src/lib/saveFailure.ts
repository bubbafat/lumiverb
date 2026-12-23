import { ApiError } from "../api/client";

/** What a failed save says. */
export function saveFailure(err: unknown): string {
  if (err instanceof ApiError) {
    // A proxy's error page over HTTP/2 has no JSON and no status text: no reason at all.
    const reason = err.message.trim();
    return reason ? `Couldn't save: ${reason}` : `Couldn't save: the server answered ${err.status}. Try again.`;
  }
  // fetch rejects with a TypeError when no answer came back.
  if (err instanceof TypeError) return "Couldn't reach Lumiverb. Try again.";
  // Anything else went wrong after the server answered, so it may have saved.
  return "Couldn't tell whether it was saved. Check before saving again.";
}
