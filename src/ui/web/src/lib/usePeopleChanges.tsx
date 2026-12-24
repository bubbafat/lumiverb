import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { undoPeopleChange, type PeopleChange, type UndonePeopleChange } from "../api/client";
import { useNotice } from "./useNotice";

/** Something just done to people: what to say, and what undoes it. */
export interface MadeChange {
  text: string;
  changeId: string | null | undefined;
}

export const faceCount = (n: number) => `${n.toLocaleString()} face${n === 1 ? "" : "s"}`;

/** What a change did, in words: "Bob merged into Ada". */
export function changeText(c: PeopleChange): string {
  const who = c.dismissed ? "A dismissed group" : c.name;
  switch (c.action) {
    case "merge": return `${who} merged into ${c.into_name}`;
    case "delete": return `${who} deleted`;
    case "assign": return `A group added to ${c.into_name}`;
    case "name": return `A group named ${c.into_name}`;
    case "dismiss": return "A group dismissed";
  }
}

/** What an undo did: faces someone has named since stay as they are. */
export function undoneText(u: UndonePeopleChange): string {
  return u.stayed === 0 ? "Undone." : `Undone, except ${faceCount(u.stayed)} changed since.`;
}

/**
 * Says what was just done to people, with an Undo, and undoes any change by its id. Older ones are on the Recent
 * changes page. A page left behind by what it did (a person merged away) hands it to the next: `peopleChangeState`.
 *
 * Render `ui` once in the page.
 */
export function usePeopleChanges(onUndone?: (changeId: string) => void) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const { setNotice, say, ui } = useNotice({ busy: busy !== null, onUndo: (n) => void n.undo?.() });

  const undo = async (changeId: string) => {
    setBusy(changeId);
    try {
      const undone = await undoPeopleChange(changeId);
      setNotice({ text: undoneText(undone) });
      // Whose any face is may have changed, wherever it's shown. The unnamed groups on screen aren't loaded again:
      // they'd move while someone works through them (PeoplePage).
      void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "face-clusters" });
      void queryClient.invalidateQueries({ queryKey: ["face-clusters"], refetchType: "none" });
      onUndone?.(changeId);
    } catch (err) {
      say(`Couldn't undo: ${err instanceof Error ? err.message : String(err)}`);
      void queryClient.invalidateQueries({ queryKey: ["people-changes"] });  // undone or expired elsewhere, it goes
    } finally {
      setBusy(null);
    }
  };

  const made = ({ text, changeId }: MadeChange) =>
    setNotice({ text, undo: changeId ? () => undo(changeId) : undefined });

  return { made, undo, busy, say, ui };
}

/** Navigation state that says, on the next page, what was just done. */
export const peopleChangeState = (made: MadeChange) => ({ peopleChange: made });

/** Shows what the page before did, once: a reload doesn't offer an Undo for something long gone. */
export function useArrivedChange(made: (change: MadeChange) => void) {
  const location = useLocation();
  const navigate = useNavigate();
  const arrived = useRef((location.state as { peopleChange?: MadeChange } | null)?.peopleChange);
  useEffect(() => {
    if (!arrived.current) return;
    made(arrived.current);
    arrived.current = undefined;
    navigate(location.pathname + location.search, { replace: true, state: null });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
}
