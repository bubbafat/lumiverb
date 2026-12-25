import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { getFilteredFacets } from "../../api/client";
import { INCOMPLETE_FILTER, INCOMPLETE_HELP } from "../../lib/incomplete";

const linkClass = "text-sm text-indigo-300 hover:text-indigo-200";

/** How many files are missing their end, in the libraries this person sees: nothing when there are none. The count
 * is the filter's own, so View shows as many as it says. Gray: they're in Lumiverb, and nothing waits for them. */
export function IncompleteFiles() {
  const { data: facets } = useQuery({
    queryKey: ["facets", "incomplete"],
    queryFn: () => getFilteredFacets([INCOMPLETE_FILTER]),
    staleTime: 60_000,
  });
  const count = facets?.cut_off_count ?? 0;
  if (count === 0) return null;
  return (
    <div className="space-y-1 pt-2 text-sm">
      <p className="text-gray-400">
        {count === 1 ? "1 file is incomplete." : `${count.toLocaleString()} files are incomplete.`}
      </p>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        <Link to={`/browse?f=${INCOMPLETE_FILTER.type}:${INCOMPLETE_FILTER.value}`} className={linkClass}
          aria-label="View: incomplete files">
          View
        </Link>
        <a href={INCOMPLETE_HELP} target="_blank" rel="noopener noreferrer" className={linkClass}
          aria-label="Help: incomplete files">
          Help
        </a>
      </div>
    </div>
  );
}
