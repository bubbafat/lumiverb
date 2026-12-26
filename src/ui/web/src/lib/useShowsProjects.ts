import { useQuery } from "@tanstack/react-query";
import { listProjects } from "../api/client";
import { useRole } from "./useCanEdit";

/** Whether to offer the Projects page: to whoever makes projects (an editor or an admin), and to a viewer once
 * something is shared with them. */
export function useShowsProjects(enabled = true): boolean {
  const role = useRole(enabled);
  const { data: shared } = useQuery({
    queryKey: ["projects", "active"],
    queryFn: () => listProjects(),
    enabled: enabled && role === "viewer",
    staleTime: 60_000,
  });
  return role === "admin" || role === "editor" || (role === "viewer" && (shared?.length ?? 0) > 0);
}
