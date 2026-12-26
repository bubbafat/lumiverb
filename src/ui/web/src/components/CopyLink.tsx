import { linkUrl } from "../lib/linkName";
import { COPY_BY_HAND, useCopyAddress } from "../lib/useCopyAddress";

/** Copies a named link's address. Where this browser won't copy, the address is shown selected, to copy by hand. */
export function CopyLink({ name, full = false }: { name: string; full?: boolean }) {
  const { copy, shown, copied, byHand } = useCopyAddress(linkUrl(name));
  return (
    <span className="flex flex-wrap items-center gap-3">
      {(full || byHand) && (
        <span ref={shown} className="min-w-0 break-all font-mono text-xs text-gray-200">{linkUrl(name)}</span>
      )}
      <button type="button" onClick={() => void copy()} aria-label={`Copy link: ${name}`}
        className="text-sm text-indigo-300 hover:text-indigo-200">
        {copied ? "Copied" : "Copy"}
      </button>
      {byHand && <span className="text-xs text-gray-400">{COPY_BY_HAND}</span>}
    </span>
  );
}
