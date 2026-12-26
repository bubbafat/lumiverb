import { useQuery } from "@tanstack/react-query";
import { getCurrentUser, listLibraries } from "../api/client";
import { editsIt, roleOn } from "./libraryRoles";

function useMe(enabled: boolean) {
  const { data } = useQuery({
    queryKey: ["settings", "me"],
    queryFn: getCurrentUser,
    enabled,
    staleTime: 60_000,
  });
  return enabled ? data : undefined;
}

/** The signed-in person's role ("admin", "editor", "viewer"); undefined until known,
 * and when `enabled` is false (no request, as on public pages). */
export function useRole(enabled = true): string | undefined {
  return useMe(enabled)?.role;
}

/** Trying it as a viewer (a demo server's session, which reads only): nothing that changes
 * anything is offered, a rating, a saved search or a project's clips included. */
export function useIsDemo(enabled = true): boolean {
  return useMe(enabled)?.demo === true;
}

/** Whether the person may give things a link (/media/<name>): anyone signed in, as it opens only what each person can
 * see anyway, but someone trying a demo. False until it's known. */
export function useMayLink(enabled = true): boolean {
  const role = useRole(enabled);
  return !useIsDemo(enabled) && role !== undefined;
}

/** Whether the person's account may change what belongs to no one library: projects (the API's require_editor, when a
 * request names no library). A clip goes by its library's role: useCanEditClips; people by the libraries their faces
 * are in, which the server says (PersonItem.can_edit, ClusterItem.editable). */
export function useCanEdit(enabled = true): boolean {
  const role = useRole(enabled);
  return role === "admin" || role === "editor";
}

/** Whether the person may change clips in a library (archive, trash, restore, notes, tags, location, folders): its
 * editors and its admin (ADR-018 decision 8). Their role there can be higher or lower than their account's. With no
 * library (a page across libraries), whether they may in any of them; the server still checks each clip's own.
 * False until their libraries are known, and when `enabled` is false (no request, as on public pages). */
export function useCanEditClips(libraryId?: string | null, enabled = true): boolean {
  return useEditsALibrary(libraryId, enabled) ?? false;
}

/** As useCanEditClips, but undefined until it's known: for a page that says so to someone who may not. */
export function useEditsALibrary(libraryId?: string | null, enabled = true): boolean | undefined {
  const accountRole = useRole(enabled);
  const { data: libraries } = useQuery({
    queryKey: ["libraries", false],
    queryFn: () => listLibraries(false),
    enabled,
  });
  if (!enabled) return undefined;
  if (accountRole === "admin") return true;  // of every library
  if (!libraries) return undefined;
  const here = libraryId ? libraries.filter((l) => l.library_id === libraryId) : libraries;
  return here.some((l) => editsIt(roleOn(l, accountRole))) || (accountRole ? false : undefined);
}
