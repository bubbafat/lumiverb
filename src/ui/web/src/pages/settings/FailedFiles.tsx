import { useId, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, getCurrentUser, listLibraries, scanNow, type FailedFile, type ProducerWait } from "../../api/client";
import { editsIt, roleOn } from "../../lib/libraryRoles";
import { waitIsLoud, waitSentence, type WaitContext } from "../../lib/waits";

const linkClass = "text-sm text-indigo-300 hover:text-indigo-200 disabled:opacity-50";

/** The guide's section on them (docs/guide/troubleshooting.md): tests/test_docs_site.py checks it's there. */
const HELP = "https://docs.lumiverb.io/troubleshooting.html#skipped-files";

/** A library's files that failed to scan, skipped or retried later (lib/waits.ts scan_files_skipped,
 * scan_files_failed): how many, each by name with its error, Retry for the library's editors, and help. Retry asks
 * for a scan of the whole library (Scan now), which tries everything that failed in it once. */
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
  const files = wait.files ?? [];
  const more = wait.clips - files.length;
  const which = wait.reason === "scan_files_skipped" ? "skipped files" : "files with errors";
  return (
    <li data-wait={wait.reason} className="space-y-1 text-sm">
      <p className={waitIsLoud(wait) ? "text-amber-300" : "text-gray-400"}>{waitSentence(wait, say)}</p>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {editsIt(roleOn(library, user?.role)) && (
          <button type="button" className={linkClass} disabled={again.isPending || asked}
            aria-label={`Retry: ${which} in ${name}`} onClick={() => again.mutate()}>
            Retry
          </button>
        )}
        <button type="button" className={linkClass} aria-expanded={shown} aria-controls={shown ? listId : undefined}
          aria-label={`${shown ? "Hide" : "View"} error log: ${which} in ${name}`} onClick={() => setShown((v) => !v)}>
          {shown ? "Hide error log" : "View error log"}
        </button>
        <a href={HELP} target="_blank" rel="noopener noreferrer" className={linkClass} aria-label={`Help: ${which}`}>
          Help
        </a>
      </div>
      {asked && (
        <p role="status" className="text-emerald-300">
          Retrying everything that failed in {name}, starting within a minute.
        </p>
      )}
      {again.error && (
        <p role="alert" className="text-red-300">
          {again.error instanceof ApiError ? again.error.message : "Couldn't reach the server. Try again."}
        </p>
      )}
      {shown && (
        <ul id={listId} aria-label={`Error log: ${which} in ${name}`}
          className="space-y-2 rounded-md border border-gray-700/60 bg-gray-950/40 px-3 py-2">
          {files.map((f) => <File key={f.path} file={f} when={say.when} />)}
          {more > 0 && <li className="text-xs text-gray-500">and {more.toLocaleString()} more</li>}
        </ul>
      )}
    </li>
  );
}

function File({ file, when }: { file: FailedFile; when: (iso: string) => string }) {
  const times = file.tries > 1 ? `Failed ${file.tries} times` : "Failed";
  return (
    <li className="min-w-0 border-t border-gray-800 pt-2 first:border-0 first:pt-0">
      {/* "" is the library's own folder. */}
      <p className="wrap-anywhere text-gray-200">{file.path || "The library's folder"}</p>
      {file.error && <p className="wrap-anywhere text-red-200">{file.error}</p>}
      <p className="text-xs text-gray-500">
        {times}
        {file.failed_at && `, last ${when(file.failed_at)}`}.{file.next_try && ` Next try ${when(file.next_try)}.`}
      </p>
    </li>
  );
}
