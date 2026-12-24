import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";

export type Notice = { text: string; undo?: () => Promise<unknown>; error?: boolean };

/**
 * A line at the foot of the page that says what happened, or what went wrong, for a few seconds. What can be undone
 * has an Undo, which `onUndo` runs.
 *
 * Render `ui` once in the page.
 */
export function useNotice({ busy = false, onUndo }: { busy?: boolean; onUndo?: (notice: Notice) => void } = {}) {
  const [notice, setNotice] = useState<Notice | null>(null);

  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(null), notice.error ? 10_000 : 8_000);
    return () => clearTimeout(t);
  }, [notice]);

  const say = useCallback((text: string) => setNotice({ text, error: true }), []);

  // In a portal: wherever the hook lives (a sidebar with a transform, a lightbox), the notice covers the page.
  const ui = notice && createPortal(
    <div className="fixed bottom-safe-offset-20 left-1/2 z-50 w-max max-w-[calc(100vw-1rem)] -translate-x-1/2 md:bottom-6 sideways:bottom-safe-offset-12">
      <div
        role={notice.error ? "alert" : "status"}
        className={`flex items-center gap-3 rounded-xl border px-4 py-2.5 text-sm shadow-2xl backdrop-blur-xs ${
          notice.error ? "border-red-800/60 bg-red-950/95 text-red-200" : "border-gray-700 bg-gray-900/95 text-gray-200"
        }`}
      >
        <span>{notice.text}</span>
        {notice.undo && onUndo && (
          <button
            type="button"
            disabled={busy}
            onClick={() => onUndo(notice)}
            className="rounded-lg px-2 py-1 font-medium text-indigo-300 hover:bg-gray-800 disabled:opacity-50"
          >
            Undo
          </button>
        )}
        <button
          type="button"
          aria-label="Dismiss"
          onClick={() => setNotice(null)}
          className="rounded-sm px-1 text-gray-500 hover:text-gray-300"
        >
          ×
        </button>
      </div>
    </div>,
    document.body,
  );

  return { setNotice, say, ui };
}
