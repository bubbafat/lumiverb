import { ApiError } from "../api/client";

/** What the server said of the password it asked for again, for under its field; null for any other error. */
export function passwordError(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  if (error.status === 429) return "Too many tries. Wait a while (up to 15 minutes), then try again.";
  return error.code === "wrong_password" || error.code === "password_needed" ? error.message : null;
}
