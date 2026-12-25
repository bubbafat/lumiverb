import { useQuery } from "@tanstack/react-query";
import { getAiSettings, type AiJob } from "../api/client";

/** GET /v1/ai's answer: Settings › AI, setup, and where faces wait for their model's license. */
export const AI_QUERY_KEY = ["ai-settings"];

/** A job whose model has a license no server admin has accepted yet: its work waits. */
export function waitsForLicense(job: AiJob | undefined): boolean {
  return !!job?.license && !job.license.accepted;
}

/** The faces job of Settings › AI. */
export function useFacesJob(): AiJob | undefined {
  const { data } = useQuery({ queryKey: AI_QUERY_KEY, queryFn: getAiSettings });
  return data?.jobs.find((j) => j.job === "faces");
}
