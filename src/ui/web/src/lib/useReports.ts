import { useQuery } from "@tanstack/react-query";
import { getApiKey, listReports } from "../api/client";

export const REPORTS_KEY = ["reports"] as const;

/** What visitors reported and nobody has dealt with yet (GET /v1/reports): admins only, so asked only for one. */
export function useReports(enabled: boolean) {
  return useQuery({
    queryKey: REPORTS_KEY,
    queryFn: listReports,
    enabled: Boolean(getApiKey()) && enabled,
    refetchInterval: 60_000,
  });
}
