import type { useClipActions } from "../lib/useClipActions";
import type { NextPage } from "../lib/useLoadMore";
import type { RatingUpdate } from "../lib/useRatings";
import type { UseSelectionReturn } from "../lib/useSelection";
import { ColorPicker, HeartButton, StarPicker } from "./RatingControls";
import { SelectionToolbar } from "./SelectionToolbar";

/** Rating the clips picked: a heart, stars and a color, each saved for them all. */
export function RatePicked({ onRate }: { onRate: (update: RatingUpdate) => void }) {
  return (
    <>
      <HeartButton favorite={false} onClick={() => onRate({ favorite: true })} size="sm" />
      <StarPicker stars={0} onChange={(stars) => onRate({ stars })} size="sm" />
      <ColorPicker color={null} onChange={(color) => onRate({ color })} size="sm" />
    </>
  );
}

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
  /** Sending a link: anyone signed in, but someone trying a demo. */
  canShare: boolean;
  clipActions: ReturnType<typeof useClipActions>;
  onRate: (clipIds: string[], update: RatingUpdate) => void;
  onAddToProject: (clipIds: string[]) => void;
  onSetLocation: (clipIds: string[]) => void;
  onShare: (clipIds: string[]) => void;
}

const PLAIN = "rounded-lg border border-gray-600 px-3 py-1.5 text-sm font-medium text-gray-200 transition-colors hover:bg-gray-800";

/** Share the clips picked: one has its own link; more go as a project, which takes an editor to make. */
export function SharePicked({ selection, canMakeProject, onShare }: {
  selection: UseSelectionReturn;
  canMakeProject: boolean;
  onShare: (clipIds: string[]) => void;
}) {
  if (selection.count !== 1 && !canMakeProject) return null;
  return <button type="button" onClick={() => onShare(selection.toArray())} className={PLAIN}>Share</button>;
}

/** What a browse page can do with the clips picked, at the foot of the screen while there are any. */
export function SelectionActions({
  selection, list, canRate, canAddToProject, canEditClips, canShare, clipActions, onRate, onAddToProject, onSetLocation,
  onShare,
}: SelectionActionsProps) {
  return (
    <SelectionToolbar selection={selection} list={list}>
      {canRate && <RatePicked onRate={(update) => onRate(selection.toArray(), update)} />}
      {(canAddToProject || canEditClips || (canShare && selection.count === 1)) && <div className="h-4 w-px bg-gray-700" />}
      {canAddToProject && (
        <button
          type="button"
          onClick={() => onAddToProject(selection.toArray())}
          className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
        >
          Add to project
        </button>
      )}
      {canShare && <SharePicked selection={selection} canMakeProject={canAddToProject} onShare={onShare} />}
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
