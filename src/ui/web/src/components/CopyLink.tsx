import { useRef, useState } from "react";
import { copyText, selectText } from "../lib/copyText";
import { linkUrl } from "../lib/linkName";

/** Copies a named link's address. Where this browser won't copy, the address is shown selected, to copy by hand. */
export function CopyLink({ name, full = false }: { name: string; full?: boolean }) {
  const [copied, setCopied] = useState<"copied" | "select" | null>(null);
  const address = useRef<HTMLSpanElement>(null);
  async function copy() {
    if (await copyText(linkUrl(name))) {
      setCopied("copied");
    } else {
      setCopied("select");
      requestAnimationFrame(() => selectText(address.current));
    }
  }
  return (
    <span className="flex flex-wrap items-center gap-3">
      {(full || copied === "select") && (
        <span ref={address} className="min-w-0 break-all font-mono text-xs text-gray-200">{linkUrl(name)}</span>
      )}
      <button type="button" onClick={() => void copy()} aria-label={`Copy link: ${name}`}
        className="text-sm text-indigo-300 hover:text-indigo-200">
        {copied === "copied" ? "Copied" : "Copy"}
      </button>
      {copied === "select" && <span className="text-xs text-gray-400">Press ⌘C (Ctrl+C) to copy</span>}
    </span>
  );
}
