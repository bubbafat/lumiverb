import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { dismissReport, type ReportItem, type ReportList } from "../api/client";
import { useAuthenticatedImage } from "../api/useAuthenticatedImage";
import { timeAgo } from "../lib/format";
import { THUMBNAIL } from "../lib/names";
import { REPORTS_HELP, reasonsSaid, reportOpens } from "../lib/reports";
import { REPORTS_KEY } from "../lib/useReports";

const help = (
  <a href={REPORTS_HELP} target="_blank" rel="noopener noreferrer" className="text-indigo-400 hover:text-indigo-300"
     aria-label="Help: reports from visitors">Help</a>
);

function ReportRow({ item }: { item: ReportItem }) {
  const queryClient = useQueryClient();
  const { url } = useAuthenticatedImage(item.asset_id, THUMBNAIL);
  const dismiss = useMutation({
    mutationFn: () => dismissReport(item),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: REPORTS_KEY }),
  });
  return (
    <li className="flex gap-3 rounded-lg border border-gray-700/50 bg-gray-900/50 px-4 py-3">
      <Link to={reportOpens(item)} aria-hidden tabIndex={-1} className="h-16 w-20 shrink-0 overflow-hidden rounded-md bg-gray-800">
        {url && <img src={url} alt="" className="h-full w-full object-cover" />}
      </Link>
      <div className="min-w-0 flex-1 space-y-1">
        <p className="text-sm font-medium text-gray-100">{reasonsSaid(item.reasons)}</p>
        {item.notes.map((note, i) => (
          <p key={i} className="text-sm text-gray-300 [overflow-wrap:anywhere]">“{note}”</p>
        ))}
        <p className="text-xs text-gray-500 [overflow-wrap:anywhere]">
          {item.file_name} · {item.place_name} · {timeAgo(item.last_at)}
        </p>
        <div className="flex gap-4 pt-1 text-sm">
          <Link to={reportOpens(item)} className="text-indigo-400 hover:text-indigo-300" aria-label={`Open ${item.file_name}`}>Open</Link>
          <button type="button" disabled={dismiss.isPending} onClick={() => dismiss.mutate()}
                  aria-label={`Dismiss the report on ${item.file_name}`}
                  className="text-gray-400 hover:text-gray-200 disabled:opacity-50">
            Dismiss
          </button>
        </div>
        {dismiss.isError && <p role="alert" className="text-sm text-red-400">Couldn't dismiss it. Try again.</p>}
      </div>
    </li>
  );
}

/** What public pages' visitors reported, or that they can't (Admin). */
export function ReportsSection({ reports }: { reports: ReportList }) {
  return (
    <section>
      <h2 className="text-lg font-semibold text-gray-100">Reports</h2>
      {reports.full && (
        <p role="status" className="text-sm text-amber-300">The list is full: new reports aren't added until you deal with some.</p>
      )}
      <p className="mb-4 text-sm text-gray-500">
        {reports.items.length ? "Visitors to public pages reported these." : reports.on ? "Nothing reported." : "Off: visitors can't report a photo."} {help}
      </p>
      {reports.items.length > 0 && (
        <ul aria-label="Reports" className="space-y-3">
          {reports.items.map((item) => <ReportRow key={`${item.place}:${item.place_id}:${item.asset_id}`} item={item} />)}
        </ul>
      )}
    </section>
  );
}
