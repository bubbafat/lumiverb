import { useQuery } from "@tanstack/react-query";
import { Link, Navigate, useParams } from "react-router-dom";
import { ApiError, getApiKey, openLink } from "../api/client";
import { LoadFailed } from "../components/LoadFailed";
import { linkGoesTo, LINKS_HELP } from "../lib/linkName";
import { isGone } from "../lib/loadFailure";

/** /media/<name>: straight on to what the name opens now. Signed out, it's asked for first unless anyone may see it. */
export default function NamedLinkPage() {
  const { name = "" } = useParams<{ name: string }>();
  const signedIn = getApiKey() !== "";
  const { data: link, error, refetch } = useQuery({
    queryKey: ["named-link", name, signedIn],
    queryFn: () => openLink(name),
    // Never from an earlier look: it may open something else since.
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,  // one answer is enough: asking again would put "Loading..." over it
    retry: (failures, err) => failures < 1 && !(err instanceof ApiError && [401, 404].includes(err.status)),
  });

  if (link) return <Navigate to={linkGoesTo(link)} replace />;
  if (error instanceof ApiError && error.status === 401) {
    return <Navigate to={`/login?${new URLSearchParams({ next: `/media/${encodeURIComponent(name)}` })}`} replace />;
  }
  return (
    <div className="flex h-screen flex-col items-center justify-center gap-3 bg-gray-950 px-6 text-center text-gray-400">
      {!error ? (
        <p>Loading...</p>
      ) : isGone(error) ? (
        <>
          <p role="alert">This link doesn&apos;t open anything you can see.</p>
          <p className="flex gap-4 text-sm">
            <Link to="/" className="text-indigo-300 hover:text-indigo-200">Go to Lumiverb</Link>
            <a href={LINKS_HELP} target="_blank" rel="noopener noreferrer" className="text-indigo-300 hover:text-indigo-200">
              Help
            </a>
          </p>
        </>
      ) : (
        <LoadFailed what="this link" error={error} onRetry={() => void refetch()} />
      )}
    </div>
  );
}
