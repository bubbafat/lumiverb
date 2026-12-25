import type { ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ApiError, acceptModelLicense, getCurrentUser, type AiJob } from "../api/client";
import { AI_QUERY_KEY, useFacesJob, waitsForLicense } from "../lib/aiSettings";

/** The license of a job's model, until a server admin accepts it: its whole text, its link and, for them, Accept.
 * Then what happens next. Not accepting is leaving it: nothing's downloaded, and the job's work waits. */
export function ModelLicense({ job, children }: { job: AiJob; children?: ReactNode }) {
  const queryClient = useQueryClient();
  const { data: user } = useQuery({ queryKey: ["settings", "me"], queryFn: getCurrentUser });
  const accept = useMutation({
    mutationFn: (version: string) => acceptModelLicense(job.job, version),
    onSuccess: (saved) => {
      queryClient.setQueryData(AI_QUERY_KEY, saved);
      void queryClient.invalidateQueries({ queryKey: ["producers"] });
    },
    // Its text changed since the page read it: the newer one is read again, to accept.
    onError: (e) => {
      if (e instanceof ApiError && e.code === "acknowledgment_required") {
        void queryClient.invalidateQueries({ queryKey: AI_QUERY_KEY });
      }
    },
  });
  const license = job.license;
  if (!license) return null;
  if (license.accepted) {
    return accept.isSuccess ? (
      <p role="status" className="text-sm text-emerald-300">
        Accepted. {job.label} start within a minute or so; the model is downloaded first, once.
      </p>
    ) : null;
  }
  const changed = accept.error instanceof ApiError && accept.error.code === "acknowledgment_required";
  return (
    <section aria-label={license.title}
             className="space-y-3 rounded-md border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-100">
      <h3 className="font-semibold text-amber-200">{license.title}</h3>
      {license.text.split("\n\n").map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
      <p className="flex flex-wrap gap-x-4">
        {license.links.map((link) => (
          <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
            {link.label}
          </a>
        ))}
      </p>
      {children}
      {user?.server_admin ? (
        <button type="button" disabled={accept.isPending} onClick={() => accept.mutate(license.version)}
                className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50">
          {accept.isPending ? "Accepting…" : "Accept"}
        </button>
      ) : user && (
        <p className="text-amber-200/80">{job.label} wait until this server&apos;s admin accepts it.</p>
      )}
      {accept.isError && (
        <p role="alert" className="text-red-300">
          {changed ? "Its text changed since this page opened. Read it again, then accept."
            : accept.error instanceof ApiError ? accept.error.message : "Couldn't reach the server. Try again."}
        </p>
      )}
    </section>
  );
}

/** Where there are no faces: that they wait for the license, and where it is; else what's given. */
export function FacesWaitForLicense({ children }: { children: ReactNode }) {
  const job = useFacesJob();
  if (!waitsForLicense(job)) return <>{children}</>;
  return (
    <>
      No faces are found until {job!.license!.title} is accepted in{" "}
      <Link to="/settings/ai" className="text-indigo-300 underline hover:text-indigo-200">Settings → AI</Link>.
    </>
  );
}
