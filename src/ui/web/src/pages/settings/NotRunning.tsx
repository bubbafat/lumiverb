import { useId, useState } from "react";
import { Link } from "react-router-dom";
import type { Eta, SchedulerStatus } from "../../api/client";
import { about } from "../../lib/format";

type NotCounted = NonNullable<Eta["not_counted"]>[number];

/** The guide's section on them (docs/guide/processing.md): tests/test_docs_site.py checks it's there. */
const HELP = "https://docs.lumiverb.io/processing.html#features-that-are-off";

const linkClass = "text-sm text-indigo-300 hover:text-indigo-200";

/** Why producers with work aren't running, in the order they're said, each with what to do about it and who can:
 * an account admin chooses models and machines, a server admin accepts licenses. A pause's switch is right below.
 * The command line says the same (NOT_RUNNING in src/client/cli/commands/producers.py). */
const CAUSES: { why: NotCounted["why"]; one: string; many: string; act?: string; by?: "admin" | "server_admin" }[] = [
  { why: "off", one: "needs an AI model", many: "need an AI model", act: "Choose a model", by: "admin" },
  { why: "license", one: "needs a license accepted", many: "need a license accepted", act: "See the license",
    by: "server_admin" },
  { why: "no_machine", one: "needs a machine", many: "need a machine", act: "Add a machine", by: "admin" },
  { why: "offline", one: "waits for a machine that's offline", many: "wait for a machine that's offline",
    act: "See why", by: "admin" },
  { why: "unusable", one: "has a machine that can't be used", many: "have a machine that can't be used",
    act: "See why", by: "admin" },
  { why: "paused", one: "is paused", many: "are paused" },
];

/** These are off until someone sets them up; the rest will run again. */
const OFF = ["off", "license", "no_machine"];
/** Something broke, so with only these left nothing says "Caught up." */
const BROKEN = ["offline", "unusable"];

/** "Caught up. 5 features are off." */
export function headline(eta: Eta, state: SchedulerStatus["state"]): string {
  if (state === "paused") return "Paused.";
  const leftOut = eta.not_counted ?? [];
  const stopped = leftOut.filter((n) => n.why !== "not_known_yet");
  const first = eta.caught_up === null && (stopped.length < leftOut.length || stopped.length === 0)
    ? "Working out how long is left."
    : eta.caught_up ? `${capital(about(eta.caught_up))} left.`
    : stopped.some((n) => BROKEN.includes(n.why)) ? "" : "Caught up.";
  if (stopped.length === 0) return first;
  const one = stopped.length === 1;
  const are = one ? "is" : "are";
  const how = stopped.every((n) => OFF.includes(n.why)) ? `${are} off`
    : stopped.every((n) => n.why === "paused") ? `${are} paused` : `${are}n't running`;
  return `${first} ${stopped.length} ${one ? "feature" : "features"} ${how}.`.trim();
}

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** How long until everything is made, then what isn't running: how many for each cause, with a link to what can be
 * done about it, which they are, and help (Robert, Dec 25: a short message, then links). */
export function NotRunning({ eta, state, admin, serverAdmin }: {
  eta: Eta; state: SchedulerStatus["state"]; admin: boolean; serverAdmin: boolean;
}) {
  const [shown, setShown] = useState(false);
  const listId = useId();
  const leftOut = state === "paused" ? [] : eta.not_counted ?? [];
  const lines = [
    ...CAUSES.map((c) => ({ ...c, which: leftOut.filter((n) => n.why === c.why) })),
    // Being made, only without a time: said when the rest has one.
    { why: "not_known_yet", one: "has no estimate yet", many: "have no estimate yet", act: undefined, by: undefined,
      which: eta.caught_up === null ? [] : leftOut.filter((n) => n.why === "not_known_yet") },
  ].filter((line) => line.which.length > 0);
  return (
    <div className="space-y-1">
      <p className="font-medium text-gray-100">{headline(eta, state)}</p>
      {lines.length > 0 && (
        <>
          <ul id={listId} aria-label="Left out of the time" className="space-y-0.5">
            {lines.map((line) => {
              const count = line.which.length;
              const can = line.by === "server_admin" ? serverAdmin : admin;
              return (
                <li key={line.why} data-why={line.why} className="text-gray-300">
                  <span className="flex flex-wrap items-baseline gap-x-3">
                    <span>{count} {count === 1 ? line.one : line.many}</span>
                    {line.act && can && <Link to="/settings/ai" className={linkClass}>{line.act}</Link>}
                  </span>
                  {shown && <span className="block text-gray-400">{line.which.map((n) => n.title).join(", ")}</span>}
                </li>
              );
            })}
          </ul>
          <p className="flex flex-wrap gap-x-4">
            <button type="button" className={linkClass} aria-expanded={shown} aria-controls={listId}
              onClick={() => setShown((v) => !v)}>
              {shown ? "Hide which" : "Show which"}
            </button>
            <a href={HELP} target="_blank" rel="noopener noreferrer" className={linkClass}
              aria-label="Help: features that aren't running">
              Help
            </a>
          </p>
        </>
      )}
    </div>
  );
}
