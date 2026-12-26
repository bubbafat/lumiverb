import { useId, type ReactNode } from "react";
import { useEscape } from "../lib/useEscape";
import { useFocusBack } from "../lib/useFocusBack";

interface Props {
  /** The question. */
  title: string;
  /** What happens then, in a sentence or two. */
  children: ReactNode;
  /** The help page's address about it. */
  help: string;
  /** The button that goes ahead, and what it says meanwhile. */
  yes: string;
  going: string;
  busy: boolean;
  /** Not yet: what it would do is still being looked up. */
  waiting?: boolean;
  /** Why it failed. */
  error?: string | null;
  onYes: () => void;
  onClose: () => void;
}

/** A question before something that takes away, with what it does. Nothing closes it while it's being done, so how
 * it went is said here. */
export function AskModal({ title, children, help, yes, going, busy, waiting = false, error, onYes, onClose }: Props) {
  const id = useId();
  const close = () => { if (!busy) onClose(); };
  useFocusBack();
  useEscape(close);
  return (
    <div className="fixed inset-0 z-60 flex items-center justify-center bg-black/60 p-4" onClick={close}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-text`}
        className="w-full max-w-md space-y-4 rounded-xl bg-gray-900 p-4 shadow-2xl sm:p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id={`${id}-title`} className="text-lg font-semibold text-gray-100 [overflow-wrap:anywhere]">{title}</h2>
        <div id={`${id}-text`} className="space-y-2 text-sm text-gray-300">{children}</div>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        <div className="flex items-center gap-3">
          <a href={help} target="_blank" rel="noopener noreferrer"
             className="mr-auto text-sm text-indigo-300 hover:text-indigo-200">Help</a>
          {/* The answer that changes nothing has the keyboard. */}
          <button type="button" autoFocus onClick={close} disabled={busy}
                  className="px-2 py-1.5 text-sm text-gray-400 hover:text-gray-200 disabled:opacity-50">Cancel</button>
          <button type="button" onClick={onYes} disabled={busy || waiting}
                  className="rounded-md bg-red-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-600 disabled:opacity-50">
            {busy ? going : yes}
          </button>
        </div>
      </div>
    </div>
  );
}
