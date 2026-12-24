import { useEffect, useRef, useState } from "react";
import { onPasswordNeeded, passwordNotGiven, type SendWithPassword } from "../api/client";
import { passwordError } from "../lib/passwordError";
import YourPassword from "./YourPassword";

interface Asked {
  send: SendWithPassword;
  done: (answer: unknown) => void;
  failed: (error: unknown) => void;
}

/**
 * "Your password", asked in one window for every change that gives someone or something more than it had (the server
 * says which: routers/auth.py person_confirms). It sends the change again with what's typed, and stays open while it's
 * the password that's refused; any other answer closes it and is the form's own to show. The tick keeps the server
 * from asking again until they sign out. The password is kept nowhere once it's answered.
 */
export default function PasswordWindow() {
  const [asked, setAsked] = useState<Asked | null>(null);
  useEffect(() => {
    // One at a time: a second change waits for the first one's answer.
    let last: Promise<unknown> = Promise.resolve();
    return onPasswordNeeded((send) => {
      const answer = last.then(() => new Promise<unknown>((done, failed) => setAsked({ send, done, failed })));
      last = answer.then(() => undefined, () => undefined);
      return answer;
    });
  }, []);
  // A window of its own for each: nothing typed or ticked is left from the one before.
  const nth = useRef(0);
  const shown = useRef<Asked | null>(null);
  if (shown.current !== asked) {
    shown.current = asked;
    nth.current += 1;
  }
  return asked && <Window key={nth.current} asked={asked} onClosed={() => setAsked(null)} />;
}

function Window({ asked, onClosed }: { asked: Asked; onClosed: () => void }) {
  const [password, setPassword] = useState("");
  const [remember, setRemember] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const form = useRef<HTMLFormElement>(null);

  // Typed into at once, and what was clicked has the keyboard again after.
  useEffect(() => {
    const before = document.activeElement;
    form.current?.querySelector("input")?.focus();
    return () => {
      if (before instanceof HTMLElement) before.focus();
    };
  }, []);

  const cancel = () => {
    if (sending) return;  // on its way: it may be done already
    onClosed();
    asked.failed(passwordNotGiven());
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password || sending) return;
    setSending(true);
    setError(null);
    try {
      const answer = await asked.send(password, remember);
      onClosed();
      asked.done(answer);
    } catch (err) {
      if (passwordError(err)) {
        setError(err);
        setSending(false);
        form.current?.querySelector("input")?.focus();
      } else {
        onClosed();
        asked.failed(err);
      }
    }
  };

  // Tab goes round inside it.
  const stayInside = (e: React.KeyboardEvent) => {
    const stops = [...(form.current?.querySelectorAll<HTMLElement>("input, button:not(:disabled)") ?? [])];
    const [first, last] = [stops[0], stops[stops.length - 1]];
    if (e.shiftKey ? document.activeElement === first : document.activeElement === last) {
      e.preventDefault();
      (e.shiftKey ? last : first)?.focus();
    }
  };

  return (
    <div
      className="fixed inset-0 z-60 flex items-center justify-center bg-black/60 p-4"
      // The page under it (its shortcuts, a dialog it was asked from) hears no key pressed here.
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Escape") cancel();
        else if (e.key === "Tab") stayInside(e);
      }}
    >
      <form
        ref={form}
        role="dialog"
        aria-modal="true"
        aria-labelledby="password-window-title"
        aria-describedby="password-window-why"
        className="w-full max-w-sm rounded-xl bg-gray-900 p-4 shadow-2xl sm:p-6"
        onSubmit={(e) => void submit(e)}
      >
        <h2 id="password-window-title" className="text-lg font-semibold text-gray-100">Confirm it&apos;s you</h2>
        <p id="password-window-why" className="mb-4 mt-1 text-sm text-gray-400">
          This gives someone or something more access, so Lumiverb checks.
        </p>
        <YourPassword value={password} onChange={setPassword} error={error} />
        <label className="mt-3 flex items-center gap-2 text-sm text-gray-300">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          Don&apos;t ask again until I sign out
        </label>
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={cancel}
            disabled={sending}
            className="rounded-lg px-4 py-2 text-sm text-gray-300 hover:bg-gray-800 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={sending || !password}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {sending ? "Checking…" : "Continue"}
          </button>
        </div>
      </form>
    </div>
  );
}
