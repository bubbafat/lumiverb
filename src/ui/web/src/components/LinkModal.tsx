import { useEffect, useId, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, listLinks, saveLink, type LinkTarget } from "../api/client";
import { LINKS_HELP, linkName, linkUrl } from "../lib/linkName";
import { saveFailure } from "../lib/saveFailure";
import { useEscape } from "../lib/useEscape";
import { useFocusBack } from "../lib/useFocusBack";
import { CopyLink } from "./CopyLink";

interface Props {
  /** "photo", "video", "project" or "library". */
  what: string;
  /** What the link opens: one id. */
  target: LinkTarget;
  onClose: () => void;
}

const quiet = "text-sm text-indigo-300 hover:text-indigo-200";
const primary = "rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50";

/** Link to this…: a name for a photo, a video, a project or a library (/media/<name>), or a name already in use, to
 * open this instead. The server says when it opens something else, and it changes only once that's been seen. */
export function LinkModal({ what, target, onClose }: Props) {
  const queryClient = useQueryClient();
  const field = useId();
  const names = useId();
  const form = useRef<HTMLFormElement>(null);
  const [typed, setTyped] = useState<string | null>(null);
  const { data: links } = useQuery({ queryKey: ["links"], queryFn: listLinks });
  const mine = links?.items.filter((l) => l.mine) ?? [];
  const already = mine.find((l) => Object.entries(target).every(([key, id]) => l[key as keyof LinkTarget] === id)
    && l.kind === kindOf(target));
  const name = linkName(typed ?? already?.name ?? "");

  const save = useMutation({
    mutationFn: (replace: boolean) => saveLink(name, target, replace),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["links"] }),
    onError: (err) => setInUse(err instanceof ApiError && err.code === "link_in_use" ? err.message : null),
  });
  // What the name opens now, until that's answered.
  const [inUse, setInUse] = useState<string | null>(null);

  useFocusBack();
  useEscape(onClose);
  // The question takes the field's place: the keyboard is on its answer.
  const asking = inUse !== null || save.isSuccess;
  useEffect(() => {
    if (asking) form.current?.querySelector<HTMLElement>("[data-next]")?.focus();
  }, [asking]);

  const help = <a href={LINKS_HELP} target="_blank" rel="noopener noreferrer" className={`mr-auto ${quiet}`}>Help</a>;
  const cancel = (label: string, onClick: () => void) => (
    <button type="button" onClick={onClick} className="px-2 py-1.5 text-sm text-gray-400 hover:text-gray-200">{label}</button>
  );
  return (
    <div className="fixed inset-0 z-60 flex items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <form
        ref={form}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${field}-title`}
        className="w-full max-w-md space-y-4 rounded-xl bg-gray-900 p-4 shadow-2xl sm:p-6"
        onClick={(e) => e.stopPropagation()}
        onSubmit={(e) => {
          e.preventDefault();
          if (name && !save.isPending && !asking) save.mutate(false);
        }}
      >
        <h2 id={`${field}-title`} className="text-lg font-semibold text-gray-100">Link to this {what}</h2>
        {save.data ? (
          <>
            <p role="status" className="text-sm text-gray-300">{save.data.name} opens this {what}.</p>
            <CopyLink name={save.data.name} full />
            <div className="flex items-center gap-3">
              {help}
              <button type="button" data-next onClick={onClose} className={primary}>Done</button>
            </div>
          </>
        ) : inUse ? (
          <>
            <p role="alert" className="text-sm text-amber-300">{inUse}</p>
            <div className="flex flex-wrap items-center gap-3">
              {help}
              {cancel("Cancel", () => {
                setInUse(null);
                save.reset();
              })}
              <button type="button" data-next disabled={save.isPending} onClick={() => save.mutate(true)} className={primary}>
                {save.isPending ? "Saving..." : "Open this one instead"}
              </button>
            </div>
          </>
        ) : (
          <>
            <div>
              <label htmlFor={field} className="mb-1 block text-sm text-gray-400">Name</label>
              <input
                id={field}
                type="text"
                list={names}
                autoFocus
                maxLength={80}
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                value={typed ?? already?.name ?? ""}
                onChange={(e) => {
                  setTyped(e.target.value);
                  save.reset();
                }}
                placeholder="picture-of-me"
                aria-describedby={`${field}-url`}
                className="w-full rounded-md border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 placeholder-gray-500 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500"
              />
              <datalist id={names}>{mine.map((l) => <option key={l.name} value={l.name} />)}</datalist>
              <p id={`${field}-url`} className="mt-2 break-all font-mono text-xs text-gray-400">
                {linkUrl(name || "…")}
              </p>
            </div>
            {save.error && <p role="alert" className="text-sm text-red-400">{saveFailure(save.error)}</p>}
            <div className="flex items-center gap-3">
              {help}
              {cancel("Cancel", onClose)}
              <button type="submit" disabled={!name || save.isPending} className={primary}>
                {save.isPending ? "Saving..." : "Save"}
              </button>
            </div>
          </>
        )}
      </form>
    </div>
  );
}

function kindOf(target: LinkTarget): string {
  return target.asset_id ? "asset" : target.project_id ? "project" : "library";
}
