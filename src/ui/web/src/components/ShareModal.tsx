import { useEffect, useId, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createProject, getAsset } from "../api/client";
import { apiPath } from "../api/paths";
import { mediaCount } from "../lib/format";
import { clipPage } from "../lib/linkName";
import { loadFailure } from "../lib/loadFailure";
import { saveFailure } from "../lib/saveFailure";
import { COPY_BY_HAND, useCopyAddress } from "../lib/useCopyAddress";
import { useEscape } from "../lib/useEscape";
import { useFocusBack } from "../lib/useFocusBack";

export interface Shared {
  /** The clips picked. */
  assetIds: string[];
  /** The days they were taken, which name the project made of several; "" when none has a date (daysTaken). */
  days: string;
}

interface Props {
  what: Shared;
  onClose: () => void;
  /** A project was made of them. */
  onMade: () => void;
}

/** The guide's section (docs/guide/ratings-projects-sharing.md): tests/test_docs_site.py checks it's there. */
const HELP = "https://docs.lumiverb.io/ratings-projects-sharing.html#share-what-youve-selected";

const quiet = "px-2 py-1.5 text-sm text-gray-400 hover:text-gray-200 disabled:opacity-50";
const primary = "rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50";

/** A link to send: to one clip, or to a project made of several, as the iPhone app does it. It gives nobody access:
 * whoever opens it sees what they can see already. */
export function ShareModal({ what: { assetIds, days }, onClose, onMade }: Props) {
  const queryClient = useQueryClient();
  const id = useId();
  const box = useRef<HTMLFormElement>(null);
  const [name, setName] = useState(days || "Shared photos");
  const one = assetIds.length === 1 ? assetIds[0] : null;
  // Its address names its library, which a selection doesn't.
  const clip = useQuery({ queryKey: ["asset", one], queryFn: () => getAsset(one!), enabled: one !== null });

  const make = useMutation({
    mutationFn: () => createProject(name.trim(), { asset_ids: assetIds, visibility: "shared", sort_order: "taken_at" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      onMade(); // nothing's picked any more: sharing again would make another
    },
  });
  // Set at once, so a quick second Enter can't make a second project.
  const making = useRef(false);
  const share = () => {
    if (!name.trim() || making.current || one || make.data) return;
    making.current = true;
    make.mutate(undefined, { onSettled: () => { making.current = false; } });
  };

  // Not while it's being made: how that went is said here.
  const close = () => { if (!making.current) onClose(); };
  useFocusBack();
  useEscape(close);

  const page = make.data ? apiPath`/projects/${make.data.project_id}` : clip.data ? clipPage(clip.data) : null;
  const address = window.location.origin + (page ?? "");
  const { copy, shown, copied, byHand } = useCopyAddress(address);
  // The link takes the field's place: the keyboard is on copying it.
  const ready = page !== null;
  useEffect(() => {
    if (ready) box.current?.querySelector<HTMLElement>("[data-next]")?.focus();
  }, [ready]);

  const problem = clip.error ? loadFailure("its link", clip.error) : make.error ? saveFailure(make.error) : null;
  return (
    <div className="fixed inset-0 z-60 flex items-center justify-center bg-black/60 p-4" onClick={close}>
      <form
        ref={box}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        className="w-full max-w-md space-y-4 rounded-xl bg-gray-900 p-4 shadow-2xl sm:p-6"
        onClick={(e) => e.stopPropagation()}
        onSubmit={(e) => {
          e.preventDefault();
          share();
        }}
      >
        <h2 id={`${id}-title`} className="text-lg font-semibold text-gray-100">
          {one ? "Share this" : `Share ${mediaCount(assetIds.length)}`}
        </h2>
        {page ? (
          <>
            <p role="status" className="text-sm text-gray-300">
              {one ? "Opens for people who can see it already."
                : "Opens for everyone in your account. They see only what they can see already."}
            </p>
            <p className="break-all font-mono text-xs text-gray-200"><span ref={shown}>{address}</span></p>
            {byHand && <p role="status" className="text-xs text-gray-400">{COPY_BY_HAND}</p>}
          </>
        ) : one ? (
          !problem && <p role="status" className="text-sm text-gray-400">Loading…</p>
        ) : (
          <>
            <p id={`${id}-what`} className="text-sm text-gray-300">
              Makes a project everyone in your account can open. They see only what they can see already.
            </p>
            <div>
              <label htmlFor={`${id}-name`} className="mb-1 block text-sm text-gray-400">Name</label>
              <input
                id={`${id}-name`}
                type="text"
                autoFocus
                autoComplete="off"
                value={name}
                disabled={make.isPending}
                onChange={(e) => {
                  setName(e.target.value);
                  make.reset();
                }}
                aria-describedby={`${id}-what`}
                className="w-full rounded-md border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500"
              />
            </div>
          </>
        )}
        {problem && <p role="alert" className="text-sm text-red-400">{problem}</p>}
        <div className="flex items-center gap-3">
          <a href={HELP} target="_blank" rel="noopener noreferrer" className="mr-auto text-sm text-indigo-300 hover:text-indigo-200">Help</a>
          {page ? (
            <>
              <button type="button" onClick={onClose} className={quiet}>Done</button>
              <button type="button" data-next onClick={() => void copy()} className={primary}>
                <span aria-live="polite">{copied ? "Copied" : "Copy link"}</span>
              </button>
            </>
          ) : (
            <>
              <button type="button" onClick={close} disabled={make.isPending} className={quiet}>
                Cancel
              </button>
              {!one && (
                <button type="submit" disabled={!name.trim() || make.isPending} className={primary}>
                  {make.isPending ? "Sharing..." : "Share"}
                </button>
              )}
            </>
          )}
        </div>
      </form>
    </div>
  );
}
