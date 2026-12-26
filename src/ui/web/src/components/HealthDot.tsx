import type { HealthState } from "../api/client";

const COLOR: Record<HealthState, string> = {
  green: "bg-emerald-500",
  yellow: "bg-amber-400",
  red: "bg-red-500",
};

const SAYS: Record<HealthState, string> = {
  green: "OK",
  yellow: "Needs a look",
  red: "Not working",
};

/** A green, yellow or red dot, named for screen readers. */
export function HealthDot({ state, label, className = "" }: { state: HealthState; label?: string; className?: string }) {
  return (
    <span
      role="img"
      aria-label={label ?? SAYS[state]}
      title={label ?? SAYS[state]}
      className={`inline-block h-2 w-2 shrink-0 rounded-full ${COLOR[state]} ${className}`}
    />
  );
}

/** How many reports from visitors wait, by the Admin link's word, or on its icon where it has no word beside it: a
 * number of its own, never the health dot, which says something is broken. */
export function ReportsMark({ waiting, onIcon = false }: { waiting: number; onIcon?: boolean }) {
  if (!waiting) return null;
  const said = `${waiting} ${waiting === 1 ? "report" : "reports"} from visitors: see Admin`;
  return (
    <span role="img" aria-label={said} title={said}
          className={`min-w-4 rounded-full bg-indigo-500 px-1 text-center text-[10px] font-semibold leading-4 text-white ${
            onIcon ? "absolute -left-3.5 -top-1.5 ring-2 ring-gray-950" : "ml-auto"}`}>
      {waiting}
    </span>
  );
}

/** The Admin link's dot over its icon, when the system needs a look. */
export function AdminAlertDot({ alert }: { alert: "yellow" | "red" | null }) {
  if (!alert) return null;
  return (
    <HealthDot
      state={alert}
      label={alert === "red" ? "Something isn't working: see Admin" : "Something needs a look: see Admin"}
      className="absolute -right-0.5 -top-0.5 ring-2 ring-gray-950"
    />
  );
}
