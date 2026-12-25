import type { useClipActions } from "../lib/useClipActions";
import type { NextPage } from "../lib/useLoadMore";
import type { RatingUpdate } from "../lib/useRatings";
import type { UseSelectionReturn } from "../lib/useSelection";
import { ColorPicker, HeartButton, StarPicker } from "./RatingControls";
import { SelectionToolbar } from "./SelectionToolbar";

interface SelectionActionsProps {
  selection: UseSelectionReturn;
  /** The list they're picked from. */
  list: NextPage;
  /** Rating is a person's own, whatever their role; not trying it as a viewer. */
  canRate: boolean;
  /** Projects are the account's editors' (the API's require_editor, naming no library). */
  canAddToProject: boolean;
  /** Location, archive and trash are the library's editors'. */
  canEditClips: boolean;
  clipActions: ReturnType<typeof useClipActions>;
  onRate: (clipIds: string[], update: RatingUpdate) => void;
  onAddToProject: (clipIds: string[]) => void;
  onSetLocation: (clipIds: string[]) => void;
}

const PLAIN = "rounded-lg border border-gray-600 px-3 py-1.5 text-sm font-medium text-gray-200 transition-colors hover:bg-gray-800";

/** What a browse page can do with the clips picked, at the foot of the screen while there are any. */
export function SelectionActions({
  selection, list, canRate, canAddToProject, canEditClips, clipActions, onRate, onAddToProject, onSetLocation,
}: SelectionActionsProps) {
  const rate = (update: RatingUpdate) => onRate(selection.toArray(), update);
  return (
    <SelectionToolbar selection={selection} list={list}>
      {canRate && (
        <>
          <HeartButton favorite={false} onClick={() => rate({ favorite: true })} size="sm" />
          <StarPicker stars={0} onChange={(stars) => rate({ stars })} size="sm" />
          <ColorPicker color={null} onChange={(color) => rate({ color })} size="sm" />
        </>
      )}
      {(canAddToProject || canEditClips) && <div className="h-4 w-px bg-gray-700" />}
      {canAddToProject && (
        <button
          type="button"
          onClick={() => onAddToProject(selection.toArray())}
          className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
        >
          Add to project
        </button>
      )}
      {canEditClips && (
        <>
          <button type="button" onClick={() => onSetLocation(selection.toArray())} className={PLAIN}>
            Set location…
          </button>
          <button
            type="button"
            disabled={clipActions.busy}
            onClick={() => void clipActions.archive(selection.toArray())}
            title="Out of sight, kept forever with everything they have"
            className={`${PLAIN} disabled:opacity-50`}
          >
            Archive
          </button>
          <button
            type="button"
            disabled={clipActions.busy}
            onClick={() => clipActions.trash(selection.toArray())}
            className="rounded-lg border border-red-900/60 px-3 py-1.5 text-sm font-medium text-red-300 transition-colors hover:bg-red-950/50 disabled:opacity-50"
          >
            Move to trash
          </button>
        </>
      )}
    </SelectionToolbar>
  );
}
