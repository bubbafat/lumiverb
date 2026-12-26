import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ApiError, endLink, listLinks, type LinkItem } from "../../api/client";
import { CopyLink } from "../../components/CopyLink";
import { LoadFailed } from "../../components/LoadFailed";
import { shortDate } from "../../lib/format";
import { LINKS_HELP } from "../../lib/linkName";

const quiet = "text-sm text-indigo-300 hover:text-indigo-200";

/** Settings › Links: each name (/media/<name>), what it opens now, when it was made, Copy and End. An account admin's
 * list has everyone's, with who made them. */
export default function LinksSection() {
  const { data, error, refetch } = useQuery({ queryKey: ["links"], queryFn: listLinks });
  return (
    <div className="rounded-lg border border-gray-700/50 bg-gray-900/50 p-6 space-y-4">
      <div className="flex items-baseline justify-between gap-4">
        <h2 className="text-lg font-semibold text-gray-100">Links</h2>
        <a href={LINKS_HELP} target="_blank" rel="noopener noreferrer" className={quiet}>Help</a>
      </div>
      {error && !data ? (
        <LoadFailed what="the links" error={error} onRetry={() => void refetch()} />
      ) : !data ? (
        <div className="h-24 rounded-lg border border-gray-700/50 bg-gray-900/50 animate-pulse" />
      ) : data.items.length === 0 ? (
        <p className="text-sm text-gray-400">No links yet. Open a photo and choose “Link to this photo”.</p>
      ) : (
        <ul className="divide-y divide-gray-800">
          {data.items.map((link) => <Row key={link.name} link={link} />)}
        </ul>
      )}
    </div>
  );
}

function Row({ link }: { link: LinkItem }) {
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const end = useMutation({
    mutationFn: () => endLink(link.name),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["links"] }),
  });
  const whose = link.mine ? null : (link.made_by ?? "someone no longer here");
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 py-3">
      <div className="min-w-0 flex-1 basis-56">
        <Link to={`/media/${link.name}`} className="break-all text-sm font-medium text-gray-100 hover:text-indigo-300">
          {link.name}
        </Link>
        <p className="break-words text-sm text-gray-400">
          {/* Gone, or not theirs to see: an admin doesn't see someone else's private project. */}
          {link.title ? `Opens ${link.title}` : "Opens nothing you can see"}
          <span className="text-gray-500"> · made {whose && `by ${whose} `}on {shortDate(new Date(link.created_at))}</span>
        </p>
      </div>
      {asking ? (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className="text-gray-300">End it for everyone?</span>
          <button type="button" autoFocus onClick={() => setAsking(false)} className="text-gray-400 hover:text-gray-200">
            Cancel
          </button>
          <button type="button" disabled={end.isPending} onClick={() => end.mutate()}
            className="font-medium text-red-400 hover:text-red-300 disabled:opacity-50">
            End link
          </button>
        </div>
      ) : (
        <div className="flex items-center gap-4">
          <CopyLink name={link.name} />
          <button type="button" aria-label={`End link: ${link.name}`} onClick={() => setAsking(true)}
            className="text-sm text-red-400 hover:text-red-300">
            End
          </button>
        </div>
      )}
      {end.error && (
        <p role="alert" className="w-full text-sm text-red-300">
          {end.error instanceof ApiError ? end.error.message : "Couldn't reach the server. Try again."}
        </p>
      )}
    </li>
  );
}
