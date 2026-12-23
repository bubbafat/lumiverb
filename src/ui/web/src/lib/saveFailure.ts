import { ApiError } from "../api/client";

/** What a failed save says: the server's reason, or that it couldn't be reached. */
export function saveFailure(err: unknown): string {
  return err instanceof ApiError ? `Couldn't save: ${err.message}` : "Couldn't reach Lumiverb. Try again.";
}
