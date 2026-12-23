import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { createSavedView } from "../api/client";
import { saveFailure } from "../lib/saveFailure";

interface Props {
  /** The search to keep, as the address has it (f=...&sort=...). */
  queryParams: string;
  onClose: () => void;
}

/**
 * Save this search under a name (a saved search: GET /v1/views).
 *
 * A failure is said in the dialog, which stays open with the name typed, so
 * the person can try again. One save at a time: a second Enter while the first
 * is on its way saves nothing more.
 */
export function SaveSearchModal({ queryParams, onClose }: Props) {
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Set at once, before the page draws "Saving...", so a quick second Enter can't slip in.
  const busy = useRef(false);
  const queryClient = useQueryClient();

  async function save() {
    const trimmed = name.trim();
    if (!trimmed || busy.current) return;
    busy.current = true;
    setSaving(true);
    setError(null);
    try {
      await createSavedView(trimmed, queryParams);
      queryClient.invalidateQueries({ queryKey: ["saved-views"] });
      onClose();
    } catch (err) {
      setError(saveFailure(err));
    } finally {
      busy.current = false;
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="save-search-title"
        className="w-80 rounded-lg border border-gray-700 bg-gray-900 p-4 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <h3 id="save-search-title" className="mb-3 text-sm font-semibold text-gray-200">Save this search</h3>
        <input
          type="text"
          value={name}
          onChange={(e) => {
            setName(e.target.value);
            setError(null);
          }}
          onKeyDown={(e) => { if (e.key === "Enter") void save(); }}
          placeholder="Search name"
          autoFocus
          className="mb-3 w-full rounded-md border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 placeholder-gray-500 focus:border-indigo-500 focus:outline-hidden focus:ring-1 focus:ring-indigo-500"
        />
        {error && (
          <p role="alert" className="mb-3 text-xs text-red-400">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md px-3 py-1.5 text-xs text-gray-400 hover:text-gray-200"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => void save()}
            disabled={!name.trim() || saving}
            className="rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {saving ? "Saving..." : "Save"}
          </button>
        </div>
      </div>
    </div>
  );
}
