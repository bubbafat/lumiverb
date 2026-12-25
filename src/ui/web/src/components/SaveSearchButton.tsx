import { useState } from "react";
import { SaveSearchModal } from "./SaveSearchModal";

/** Save search, in a browse page's header: asks for a name and keeps it in the sidebar. search: as it's kept
 * (lib/savedSearch searchToSave). */
export function SaveSearchButton({ search }: { search: string }) {
  const [naming, setNaming] = useState(false);
  return (
    <>
      <button
        type="button"
        onClick={() => setNaming(true)}
        className="shrink-0 rounded-md bg-gray-700 px-2.5 py-1 text-xs font-medium text-gray-200 hover:bg-gray-600"
      >
        Save search
      </button>
      {naming && <SaveSearchModal queryParams={search} onClose={() => setNaming(false)} />}
    </>
  );
}
