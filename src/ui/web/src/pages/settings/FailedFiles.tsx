import { useId, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ApiError, downloadScanErrors, getCurrentUser, listLibraries, scanNow, type FailedFile, type ProducerWait,
} from "../../api/client";
import { editsIt, roleOn } from "../../lib/libraryRoles";
import { saveFile } from "../../lib/saveFile";
import { waitIsLoud, waitSentence, type WaitContext } from "../../lib/waits";

const linkClass = "text-sm text-indigo-300 hover:text-indigo-200 disabled:opacity-50";

/** Each kind of file in a library's error log, by its reason (lib/waits.ts): as the API names it, as the page does,
 * whether trying it again could help (a name must be changed first), and the guide's section on it
 * (docs/guide/troubleshooting.md: tests/test_docs_site.py checks it's there). */
const KINDS = {
  scan_files_skipped: { kind: "skipped", which: "skipped files", retry: true,
    help: "https://docs.lumiverb.io/troubleshooting.html#skipped-files" },
  scan_files_failed: { kind: "retried", which: "files with errors", retry: true,
    help: "https://docs.lumiverb.io/troubleshooting.html#skipped-files" },
  scan_names_skipped: { kind: "name", which: "files skipped for their names", retry: false,
    help: "https://docs.lumiverb.io/troubleshooting.html#names-lumiverb-cant-use" },
} as const;

const kindOf = (wait: ProducerWait) => KINDS[wait.reason as keyof typeof KINDS] ?? KINDS.scan_files_failed;

/** A library's files its scans couldn't take in: how many, Retry for the library's editors, the error log, and help.
 * Retry asks for a scan of the whole library (Scan now), which tries everything that failed in it once. */
export function FailedFiles({ wait, say }: { wait: ProducerWait; say: WaitContext }) {
  const queryClient = useQueryClient();
  const { data: user } = useQuery({ queryKey: ["settings", "me"], queryFn: getCurrentUser });
  const [shown, setShown] = useState(false);
  const listId = useId();
  const libraryId = wait.library_id ?? "";
  const name = wait.library_name || "a library";
  const { data: libraries } = useQuery({
    queryKey: ["libraries"],
    queryFn: () => listLibraries(),
    // Asked for: until the scan has started.
    refetchInterval: (query) =>
      query.state.data?.find((l) => l.library_id === libraryId)?.scan_requested_at ? 5_000 : false,
  });
  const library = libraries?.find((l) => l.library_id === libraryId);
  const asked = Boolean(library?.scan_requested_at);
  const again = useMutation({
    mutationFn: () => scanNow(libraryId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["libraries"] }),
  });
  const { which, retry, help } = kindOf(wait);
  return (
    <li data-wait={wait.reason} className="space-y-1 text-sm">
      <p className={waitIsLoud(wait) ? "text-amber-300" : "text-gray-400"}>{waitSentence(wait, say)}</p>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {retry && editsIt(roleOn(library, user?.role)) && (
          <button type="button" className={linkClass} disabled={again.isPending || asked}
            aria-label={`Retry: ${which} in ${name}`} onClick={() => again.mutate()}>
            Retry
          </button>
        )}
        <button type="button" className={linkClass} aria-expanded={shown} aria-controls={shown ? listId : undefined}
          aria-label={`${shown ? "Hide" : "View"} error log: ${which} in ${name}`} onClick={() => setShown((v) => !v)}>
          {shown ? "Hide error log" : "View error log"}
        </button>
        <a href={help} target="_blank" rel="noopener noreferrer" className={linkClass} aria-label={`Help: ${which}`}>
          Help
        </a>
      </div>
      {retry && asked && (
        <p role="status" className="text-emerald-300">
          Retrying everything that failed in {name}, starting within a minute.
        </p>
      )}
      {again.error && (
        <p role="alert" className="text-red-300">
          {again.error instanceof ApiError ? again.error.message : "Couldn't reach the server. Try again."}
        </p>
      )}
      {shown && <ErrorLog id={listId} label={`${which} in ${name}`} wait={wait} when={say.when} />}
    </li>
  );
}

/** Any number of files (Robert, Dec 25): how many each cause has, the first few with their errors, and the whole log
 * to download. */
function ErrorLog({ id, label, wait, when }: {
  id: string; label: string; wait: ProducerWait; when: (iso: string) => string;
}) {
  const files = wait.files ?? [];
  const causes = wait.causes ?? [];
  const download = useMutation({
    mutationFn: (cause?: string) =>
      downloadScanErrors(wait.library_id ?? "", { kind: kindOf(wait).kind, cause }),
    onSuccess: saveFile,
  });
  return (
    <div id={id} role="region" aria-label={`Error log: ${label}`}
      className="space-y-3 rounded-md border border-gray-700/60 bg-gray-950/40 px-3 py-2">
      {causes.length > 1 && (
        <ul aria-label={`Causes: ${label}`} className="space-y-0.5">
          {causes.map(({ cause, files: count }) => (
            <li key={cause} className="flex flex-wrap items-baseline gap-x-3 text-gray-200">
              <span className="min-w-0 wrap-anywhere">{count.toLocaleString()} · {cause || "Other errors"}</span>
              {cause && (
                <button type="button" className={linkClass} disabled={download.isPending}
                  aria-label={`Download: ${cause}`} onClick={() => download.mutate(cause)}>
                  Download
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      <button type="button" className={linkClass} disabled={download.isPending} onClick={() => download.mutate(undefined)}>
        {wait.clips === 1 ? "Download" : `Download all ${wait.clips.toLocaleString()}`}
      </button>
      {download.error && (
        <p role="alert" className="text-red-300">
          {download.error instanceof ApiError ? download.error.message : "Couldn't reach the server. Try again."}
        </p>
      )}
      <div className="space-y-2">
        {wait.clips > files.length && <p className="text-xs text-gray-500">The first {files.length}:</p>}
        <ul aria-label={`Files: ${label}`} className="space-y-2">
          {files.map((f) => <File key={f.path} file={f} when={when} />)}
        </ul>
      </div>
    </div>
  );
}

function File({ file, when }: { file: FailedFile; when: (iso: string) => string }) {
  const times = file.tries > 1 ? `Failed ${file.tries} times` : "Failed";
  return (
    <li className="min-w-0 border-t border-gray-800 pt-2 first:border-0 first:pt-0">
      {/* "" is the library's own folder. */}
      <p className="wrap-anywhere text-gray-200">{file.path || "The library's folder"}</p>
      {file.error && <p className="wrap-anywhere text-red-200">{file.error}</p>}
      {file.failed_at && (
        <p className="text-xs text-gray-500">
          {times}, last {when(file.failed_at)}.{file.next_try && ` Next try ${when(file.next_try)}.`}
        </p>
      )}
    </li>
  );
}
