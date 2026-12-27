import { useState } from "react";
import { ApiError, deleteTranscript, getAsset, uploadTranscript } from "../api/client";
import { pressedByKeyboard } from "../lib/pressedByKeyboard";

const linkClass = "text-xs text-indigo-400 hover:text-indigo-300 disabled:opacity-50";

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function Alert({ text, className = "" }: { text: string | null; className?: string }) {
  return text ? (
    <p role="alert" className={`mt-1 text-xs text-red-400 ${className}`}>
      {text}
    </p>
  ) : null;
}

interface UploadProps {
  assetId: string;
  label: string;
  className: string;
  onChanged: () => void;
  onError: (text: string | null) => void;
}

/** A file picker that uploads an SRT as a person's transcript. */
function UploadSrt({ assetId, label, className, onChanged, onError }: UploadProps) {
  return (
    <label className={className}>
      {label}
      <input
        type="file"
        accept=".srt"
        aria-label={label}
        className="hidden"
        onChange={async (e) => {
          const input = e.target;
          const file = input.files?.[0];
          if (!file) return;
          onError(null);
          try {
            await uploadTranscript(assetId, await file.text());
            onChanged();
          } catch (err) {
            onError(`Couldn't upload it: ${errorText(err)}`);
          } finally {
            input.value = "";
          }
        }}
      />
    </label>
  );
}

interface ActionsProps {
  assetId: string;
  /** Whose transcript is shown: "manual" (a person's) or the machine that made it. */
  source: string | null | undefined;
  canEdit: boolean;
  onDownload: () => void;
  /** The clip's transcript changed: reload it. */
  onChanged: () => void;
  /** A person's own was removed: what it said, for whoever offers to put it back (this row goes with it), and
   * whether Remove was pressed with the keyboard. */
  onRemoved?: (was: { srt: string; language: string | null }, byKeyboard: boolean) => void;
}

/** Download, and for editors Replace and Remove, beside a transcript. Goes in
 * a wrapping flex row after its label: the buttons move under the label when
 * they don't fit beside it, and a message takes a line of its own. */
export function TranscriptActions({ assetId, source, canEdit, onDownload, onChanged, onRemoved }: ActionsProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mine = source === "manual";
  // A clip has one transcript (Robert, Oct 9). Removing a person's lets the
  // machine make one again; removing the machine's is for good.
  const label = mine ? "Remove your transcript (the machine makes one again)" : "Remove the machine's transcript for good";

  return (
    <>
      <div className="ml-auto flex gap-3 whitespace-nowrap">
        <button type="button" className={linkClass} onClick={onDownload}>
          Download
        </button>
        {canEdit && (
          <>
            <UploadSrt
              assetId={assetId}
              label="Replace"
              className="cursor-pointer text-xs text-indigo-400 hover:text-indigo-300"
              onChanged={onChanged}
              onError={setError}
            />
            <button
              type="button"
              className="text-xs text-red-400 hover:text-red-300 disabled:opacity-50"
              aria-label={label}
              title={label}
              disabled={busy}
              onClick={async (e) => {
                const takeFocus = pressedByKeyboard(e);
                setBusy(true);
                setError(null);
                try {
                  // What a person wrote is read just before it goes: the server keeps no copy to undo with.
                  const was = mine ? await getAsset(assetId) : null;
                  await deleteTranscript(assetId, mine ? "manual" : "machine");
                  if (was?.transcript_srt) {
                    onRemoved?.({ srt: was.transcript_srt, language: was.transcript_language ?? null }, takeFocus);
                  }
                  onChanged();
                } catch (err) {
                  if (err instanceof ApiError && err.code === "transcript_changed") {
                    setError("The transcript changed meanwhile, so nothing was removed. Showing it now.");
                    onChanged();
                  } else {
                    setError(`Couldn't remove it: ${errorText(err)}`);
                  }
                } finally {
                  setBusy(false);
                }
              }}
            >
              Remove
            </button>
          </>
        )}
      </div>
      <Alert text={error} className="basis-full text-right" />
    </>
  );
}

interface EmptyProps {
  assetId: string;
  canEdit: boolean;
  onChanged: () => void;
}

/** A clip with no transcript: editors can upload one. */
export function NoTranscript({ assetId, canEdit, onChanged }: EmptyProps) {
  const [error, setError] = useState<string | null>(null);
  if (!canEdit) return <p className="text-gray-500">No transcript</p>;
  return (
    <div>
      <UploadSrt
        assetId={assetId}
        label="Upload SRT"
        className="inline-flex cursor-pointer items-center gap-1.5 rounded-sm bg-gray-700/60 px-3 py-1.5 text-xs text-gray-300 hover:bg-indigo-600/40 hover:text-indigo-200 transition-colors"
        onChanged={onChanged}
        onError={setError}
      />
      <Alert text={error} />
    </div>
  );
}
