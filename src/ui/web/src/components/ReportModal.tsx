import { useEffect, useId, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { sendReport, type PublicPage, type ReportReason } from "../api/client";
import { REASONS } from "../lib/reports";
import { useEscape } from "../lib/useEscape";
import { useFocusBack } from "../lib/useFocusBack";

interface Props {
  /** "photo" or "video". */
  what: string;
  assetId: string;
  /** The public page it's seen on. */
  page: PublicPage;
  onClose: () => void;
}

/** Report this…: a visitor to a public page tells its admins about a photo or a video. */
export function ReportModal({ what, assetId, page, onClose }: Props) {
  const id = useId();
  const [reason, setReason] = useState<ReportReason | null>(null);
  const [note, setNote] = useState("");
  const send = useMutation({ mutationFn: (why: ReportReason) => sendReport(page, assetId, why, note) });
  const done = useRef<HTMLButtonElement>(null);
  useFocusBack();
  useEscape(onClose);
  useEffect(() => {
    if (send.isSuccess) done.current?.focus();
  }, [send.isSuccess]);

  const primary = "rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50";
  return (
    <div className="fixed inset-0 z-60 flex items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        className="max-h-full w-full max-w-md space-y-4 overflow-y-auto rounded-xl bg-gray-900 p-4 shadow-2xl sm:p-6"
        onClick={(e) => e.stopPropagation()}
        onSubmit={(e) => {
          e.preventDefault();
          if (reason && !send.isPending) send.mutate(reason);
        }}
      >
        <h2 id={`${id}-title`} className="text-lg font-semibold text-gray-100">Report this {what}</h2>
        {send.isSuccess ? (
          <>
            <p role="status" className="text-sm text-gray-300">Thanks. An admin will look at it.</p>
            <div className="flex justify-end">
              <button ref={done} type="button" onClick={onClose} className={primary}>Done</button>
            </div>
          </>
        ) : (
          <>
            <fieldset className="space-y-1">
              <legend className="sr-only">Why</legend>
              {REASONS.map(([value, said], i) => (
                <label key={value} className="flex cursor-pointer items-center gap-3 rounded-md px-2 py-2 text-sm text-gray-200 hover:bg-gray-800">
                  <input type="radio" name={`${id}-reason`} value={value} autoFocus={i === 0} checked={reason === value}
                         onChange={() => setReason(value)} className="h-4 w-4 accent-indigo-500" />
                  {said}
                </label>
              ))}
            </fieldset>
            <div>
              <label htmlFor={`${id}-note`} className="mb-1 block text-sm text-gray-400">Anything to add? (optional)</label>
              <textarea id={`${id}-note`} rows={3} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)}
                        className="w-full rounded-md border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500" />
            </div>
            {send.isError && <p role="alert" className="text-sm text-red-400">Couldn't send it. Try again.</p>}
            <div className="flex items-center justify-end gap-3">
              <button type="button" onClick={onClose} className="px-2 py-1.5 text-sm text-gray-400 hover:text-gray-200">Cancel</button>
              <button type="submit" disabled={!reason || send.isPending} className={primary}>
                {send.isPending ? "Sending..." : "Send"}
              </button>
            </div>
          </>
        )}
      </form>
    </div>
  );
}
