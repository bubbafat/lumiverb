import { loadFailure } from "../lib/loadFailure";

/** In place of a list or page that didn't load: why, and another try. */
export function LoadFailed({ what, error, onRetry }: { what: string; error: unknown; onRetry: () => void }) {
  return (
    <p role="alert" className="text-sm text-red-400">
      {loadFailure(what, error)}{" "}
      <button type="button" onClick={onRetry} className="underline hover:text-red-300">
        Try again
      </button>
    </p>
  );
}
