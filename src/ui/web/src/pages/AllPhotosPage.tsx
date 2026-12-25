import { useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { listLibraries } from "../api/client";
import { BrowseView } from "../components/BrowseView";
import { EmptyBrowse } from "../components/EmptyBrowse";
import { SaveSearchModal } from "../components/SaveSearchModal";
import { ZoomControl } from "../components/ZoomControl";
import { DEFAULT_ZOOM } from "../lib/gridLayout";
import { usePageTitle } from "../lib/pageTitle";
import { useBrowseAddress } from "../lib/useBrowseAddress";
import { useIsDemo } from "../lib/useCanEdit";
import { useLocalStorage } from "../lib/useLocalStorage";
import { withoutPhoto } from "../lib/useOpenPhoto";
import { useRevisionRefresh } from "../lib/useRevisionRefresh";

/** Every library's clips together: All photos, Favorites, and the searches people save. */
export default function AllPhotosPage() {
  const address = useBrowseAddress();
  const { filters, params } = address;
  const [zoom, setZoom] = useLocalStorage("lv_grid_zoom", DEFAULT_ZOOM);
  const [savingSearch, setSavingSearch] = useState(false);
  const demo = useIsDemo();

  // Follow every library's revision, from the library list (the sidebar's
  // query): when one changes elsewhere (another tab, another person, a
  // scan), or a library comes or goes, refetch the grid and its facets, at
  // most every 30 seconds while they keep changing. Changes made here
  // refresh themselves (useClipActions invalidates everything). Sorted:
  // the server doesn't promise an order.
  const queryClient = useQueryClient();
  const { data: libraries } = useQuery({
    queryKey: ["libraries", false],
    queryFn: () => listLibraries(false),
    refetchInterval: 10_000,
  });
  const revisions = libraries
    ?.map((l) => `${l.library_id}:${l.revision ?? 0}`)
    .sort()
    .join(",");
  useRevisionRefresh("all-libraries", revisions, () => {
    void queryClient.invalidateQueries({ queryKey: ["unified-query"] });
    void queryClient.invalidateQueries({ queryKey: ["filtered-facets"] });
  });

  const favorites = filters.some((f) => f.type === "favorite" && f.value === "yes");
  const title = favorites ? "Favorites" : "All Photos";
  usePageTitle(title);

  let empty: ReactNode = null;
  if (filters.length === 0) {
    empty = <EmptyBrowse picture="photo" text="No photos yet" hint="Add a library and ingest some photos to get started." />;
  } else if (favorites && filters.length === 1) {
    empty = <EmptyBrowse picture="heart" text="No favorites yet" hint="Heart an image to add it here." />;
  }

  return (
    <div className="flex flex-col gap-4 px-6 py-6">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2 text-sm text-gray-400 min-w-0">
          <span className="text-gray-300 truncate">{title}</span>
        </div>
        <div className="flex items-center gap-2">
          {filters.length > 0 && !demo && (
            <button
              type="button"
              onClick={() => setSavingSearch(true)}
              className="rounded-md bg-gray-700 px-2.5 py-1 text-xs font-medium text-gray-200 hover:bg-gray-600"
            >
              Save search
            </button>
          )}
          <ZoomControl value={zoom} onChange={setZoom} />
        </div>
      </div>
      {savingSearch && (
        <SaveSearchModal queryParams={withoutPhoto(params)} onClose={() => setSavingSearch(false)} />
      )}

      <BrowseView address={address} zoom={zoom} empty={empty} />
    </div>
  );
}
