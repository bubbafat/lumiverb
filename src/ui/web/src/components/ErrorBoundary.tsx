import { Component, type ErrorInfo, type ReactNode } from "react";

/** What was thrown, as text for a bug report. Anything can be thrown, and this must never throw itself. */
function described(thrown: unknown, where: string): string {
  let what = "Unknown error";
  try {
    what = String(thrown);
    const stack = thrown instanceof Error && thrown.stack;
    // Safari's and Firefox's stacks leave out what it says.
    if (stack) what = stack.startsWith(what) ? stack : `${what}\n${stack}`;
  } catch {
    // It can't be put into words.
  }
  return `${what}${where ? `\n\nIn:${where}` : ""}`;
}

interface Props {
  children: ReactNode;
  /** When this changes, what's inside is tried again: the address, so that going anywhere leaves the message behind. */
  resetKey?: string;
  /** Around the whole app: the message is the whole screen. */
  wholeScreen?: boolean;
}

interface State {
  failed: boolean;
  thrown: unknown;
  where: string;
}

const FINE: State = { failed: false, thrown: null, where: "" };

/**
 * A message in place of what can't be drawn. Without one React takes the whole app away, leaving a blank screen.
 * Nothing it shows needs the rest of the app (its links load the page anew), and nothing is sent anywhere.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = FINE;

  static getDerivedStateFromError(thrown: unknown): State {
    return { failed: true, thrown, where: "" };
  }

  componentDidCatch(_thrown: unknown, info: ErrorInfo) {
    this.setState({ where: info.componentStack ?? "" });
  }

  componentDidUpdate(before: Props, was: State) {
    // Not in the step that broke it: going to a broken page changes the address too.
    if (was.failed && before.resetKey !== this.props.resetKey) this.setState(FINE);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const message = (
      <div role="alert" className="mx-auto max-w-xl px-6 py-16 text-gray-100">
        <h1 className="text-lg font-semibold">Something went wrong on this page</h1>
        <p className="mt-2 text-sm text-gray-400">The photos are safe. Only this page couldn't be shown.</p>
        <div className="mt-6 flex flex-wrap items-center gap-4">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500"
          >
            Reload the page
          </button>
          <a href="/" className="text-sm text-indigo-400 hover:text-indigo-300">Go to the start page</a>
        </div>
        <details className="mt-8 text-sm text-gray-400">
          <summary className="cursor-pointer">What went wrong</summary>
          <p className="mt-2">If it keeps happening, copy this into a bug report.</p>
          <pre className="mt-2 max-h-72 overflow-auto rounded-lg bg-gray-900 p-3 text-xs whitespace-pre-wrap select-all">
            {described(this.state.thrown, this.state.where)}
          </pre>
        </details>
      </div>
    );
    return this.props.wholeScreen ? <div className="min-h-screen bg-gray-950">{message}</div> : message;
  }
}
