import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  ApiError,
  getCurrentUser,
  getEmailSettings,
  sendTestEmail,
  setEmailSettings,
  type EmailSettings,
} from "../../api/client";
import type { PluginRunning } from "../../api/types";
import { SYSTEM_HEALTH_KEY } from "../../lib/useSystemHealth";
import { RunningLine } from "./InstalledPlugin";
import { PluginField, changedOf, rawsOf, type Raw } from "./PluginField";

export const EMAIL_QUERY_KEY = ["system", "email"];

const HELP = "https://docs.lumiverb.io/email.html";
const inputClass =
  "w-full rounded-md border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100 disabled:opacity-50";
const linkClass = "text-sm text-indigo-300 hover:text-indigo-200";
const redClass = "space-y-2 rounded-md border border-red-500/60 bg-red-500/15 px-4 py-3 text-sm text-red-100";

const DOWN: PluginRunning["state"][] = ["failing", "stopped", "off", "not_running"];

/** Email is on and can't be sent, or the last one wasn't: Settings flags it. */
export function emailHasProblem(e: EmailSettings | undefined): boolean {
  if (!e || e.sender === null) return false;
  return !!e.problem || !!e.last_error || e.links_open_at === null || (!!e.running && DOWN.includes(e.running.state));
}

function message(error: unknown): string {
  return error instanceof ApiError ? error.message : "Couldn't reach the server. Try again.";
}

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** What sends this server's email, set up and tried. Server admins only. */
export default function EmailSection() {
  const { data: user } = useQuery({ queryKey: ["settings", "me"], queryFn: getCurrentUser });
  const admin = user?.server_admin === true;
  const { data, isLoading, error } = useQuery({
    queryKey: EMAIL_QUERY_KEY,
    queryFn: getEmailSettings,
    enabled: admin,
    // Just chosen, its plug-in starts within seconds.
    refetchInterval: (q) => {
      const state = q.state.data?.running?.state;
      return state && state !== "ready" ? 2_000 : 60_000;
    },
  });
  // Both start afresh from what was saved: a test of what was chosen before says nothing of what's chosen now.
  const [saves, setSaves] = useState(0);

  if (user && !admin) {
    return (
      <Frame>
        <p className="text-sm text-gray-400">Only a server admin sets up email.</p>
      </Frame>
    );
  }
  if (error && !data) {
    return (
      <Frame>
        <p role="alert" className="text-sm text-red-300">{message(error)}</p>
      </Frame>
    );
  }
  if (isLoading || !data) {
    return <div className="h-32 rounded-lg border border-gray-700/50 bg-gray-900/50 animate-pulse" />;
  }
  return (
    <Frame>
      {data.sender !== null ? (
        <Status key={`status-${saves}`} email={data} onSaved={() => setSaves((n) => n + 1)} />
      ) : (
        <p className="text-sm text-gray-300">Email is off.</p>
      )}
      {data.senders.length > 0 ? (
        <Choice key={`choice-${saves}`} email={data} onSaved={() => setSaves((n) => n + 1)} />
      ) : (
        <p className="text-sm text-gray-400">
          No plug-in that sends email is installed.{" "}
          <a href={`${HELP}#another-way-to-send-it`} target="_blank" rel="noopener noreferrer" className={linkClass}>Help</a>
        </p>
      )}
      {data.env_unused && (
        <p className="text-xs text-gray-500">
          The <code>SMTP_</code> lines in this server&apos;s env file aren&apos;t used any more. You can delete them.
        </p>
      )}
    </Frame>
  );
}

/** Saves a choice, and shows what the server says came of it. */
function useSave(onSaved: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: setEmailSettings,
    onSuccess: (saved) => {
      queryClient.setQueryData(EMAIL_QUERY_KEY, saved);
      void queryClient.invalidateQueries({ queryKey: SYSTEM_HEALTH_KEY });
      onSaved();
    },
  });
}

function Frame({ children }: { children: React.ReactNode }) {
  return (
    <div className="space-y-6 rounded-lg border border-gray-700/50 bg-gray-900/50 p-6">
      <div>
        <h2 className="text-lg font-semibold text-gray-100">Email</h2>
        <p className="mt-1 text-sm text-gray-400">
          Lets people who forget their password get a link to choose a new one.{" "}
          <a href={HELP} target="_blank" rel="noopener noreferrer" className={linkClass}>Help</a>
        </p>
      </div>
      {children}
    </div>
  );
}

/** Whether email goes out as it's set up now, and ways to try it and to stop it. */
function Status({ email, onSaved }: { email: EmailSettings; onSaved: () => void }) {
  const queryClient = useQueryClient();
  const test = useMutation({
    mutationFn: sendTestEmail,
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: EMAIL_QUERY_KEY });
      void queryClient.invalidateQueries({ queryKey: SYSTEM_HEALTH_KEY });
    },
  });
  const off = useSave(onSaved);
  const title = email.senders.find((s) => s.plugin_id === email.sender)?.title ?? email.sender;
  const ready = email.running?.state === "ready";
  const failed = test.data && !test.data.sent ? test.data.why : null;
  const last = test.isPending ? null : (failed ?? email.last_error);
  return (
    <section className="space-y-3" aria-label="Status">
      {email.problem ? (
        <div role="alert" className={redClass}>
          <p className="font-semibold text-red-200">Email can&apos;t be sent</p>
          <p>{email.problem}. Set it up again below.</p>
        </div>
      ) : (
        <>
          {last ? (
            <div role="alert" className={redClass}>
              <p className="font-semibold text-red-200">The last email wasn&apos;t sent</p>
              <p className="wrap-break-word">{last}</p>
              <a href={`${HELP}#if-no-email-comes`} target="_blank" rel="noopener noreferrer" className={linkClass}>Help</a>
            </div>
          ) : (
            <p className="text-sm text-gray-300">
              Sent with {title}.{email.last_at && !test.data ? ` Last sent: ${when(email.last_at)}.` : ""}
            </p>
          )}
          {email.running && !ready && <RunningLine running={email.running} />}
          <Links email={email} />
        </>
      )}
      <div className="flex flex-wrap items-center gap-4">
        {!email.problem && (
          <button
            type="button"
            className="rounded-md bg-gray-700 px-4 py-2 text-sm font-medium text-gray-100 hover:bg-gray-600 disabled:cursor-not-allowed disabled:opacity-50"
            disabled={!ready || test.isPending}
            onClick={() => test.mutate()}
          >
            {test.isPending ? "Sending…" : "Send me a test email"}
          </button>
        )}
        <button type="button" className={`${linkClass} disabled:opacity-50`} disabled={off.isPending}
                onClick={() => off.mutate({ sender: null })}>
          {off.isPending ? "Turning off…" : "Turn off"}
        </button>
      </div>
      {test.data?.sent && (
        <p role="status" className="text-sm text-green-300">
          Sent to {test.data.to}. If it doesn&apos;t arrive, look in your spam folder.
        </p>
      )}
      {[test, off].map((m, i) => m.isError && (
        <p key={i} role="alert" className="text-sm text-red-300">{message(m.error)}</p>
      ))}
    </section>
  );
}

/** Where the links in its emails lead, when that's nowhere or no use. */
function Links({ email }: { email: EmailSettings }) {
  const help = (
    <a href={`${HELP}#where-the-links-lead`} target="_blank" rel="noopener noreferrer" className={linkClass}>Help</a>
  );
  if (email.links_open_at === null) {
    return (
      <p role="alert" className="text-sm text-amber-300">
        Reset links can&apos;t be sent: this server doesn&apos;t know its own address. {help}
      </p>
    );
  }
  if (email.links_only_here) {
    return (
      <p role="alert" className="text-sm text-amber-300">
        Reset links open on this computer only.{" "}
        <Link to="/settings/network" className={linkClass}>Let other devices in</Link> · {help}
      </p>
    );
  }
  return <p className="text-xs text-gray-500">Links open at {email.links_open_at}</p>;
}

/** Which of the installed plug-ins sends it, with its settings and who it's from. */
function Choice({ email, onSaved }: { email: EmailSettings; onSaved: () => void }) {
  const [pick, setPick] = useState(
    () => email.senders.find((s) => s.plugin_id === email.sender)?.plugin_id ?? email.default_sender,
  );
  const [address, setAddress] = useState(email.from_address);
  const [name, setName] = useState(email.from_name);
  const [raws, setRaws] = useState<Record<string, Record<string, Raw>>>(
    () => Object.fromEntries(email.senders.map((s) => [s.plugin_id, rawsOf(s.settings)])),
  );
  const [wrong, setWrong] = useState<Record<string, string>>({});
  const sender = email.senders.find((s) => s.plugin_id === pick);
  const raw = sender ? (raws[sender.plugin_id] ?? rawsOf(sender.settings)) : {};
  const settings = sender ? changedOf(sender.settings, raw) : {};
  const changed =
    pick !== email.sender ||
    (!!sender && (address !== email.from_address || name !== email.from_name || Object.keys(settings).length > 0));
  const save = useSave(onSaved);
  const refused = (e: unknown) => {
    if (!(e instanceof ApiError)) return;
    const field = e.code === "invalid_from" ? (e.details?.field as string | undefined) : undefined;
    setWrong(field ? { [field]: e.message } : ((e.details?.errors as Record<string, string> | undefined) ?? {}));
  };
  const set = (key: string, value: Raw) =>
    setRaws({ ...raws, [sender!.plugin_id]: { ...raw, [key]: value } });
  const field = (s: NonNullable<typeof sender>["settings"][number]) => (
    <PluginField key={s.key} pluginId={sender!.plugin_id} setting={s} raw={raw[s.key]} error={wrong[s.key]}
                 busy={save.isPending} onChange={(v) => set(s.key, v)} onClear={() => set(s.key, null)} />
  );
  const main = sender?.settings.filter((s) => !s.advanced) ?? [];
  const advanced = sender?.settings.filter((s) => s.advanced) ?? [];

  return (
    // The server says what's wrong with a value, beside its field: not the browser.
    <form
      noValidate
      aria-label="How email is sent"
      className="space-y-5"
      onSubmit={(e) => {
        e.preventDefault();
        if (!changed || !sender) return;
        setWrong({});
        save.mutate({ sender: sender.plugin_id, from_address: address, from_name: name, settings }, { onError: refused });
      }}
    >
      <div className="space-y-1">
        <label htmlFor="email-sender" className="block text-sm text-gray-300">Send with</label>
        <select id="email-sender" className={`${inputClass} sm:max-w-64`} value={pick ?? ""} disabled={save.isPending}
                aria-describedby="email-sender-about"
                onChange={(e) => { setPick(e.target.value); setWrong({}); save.reset(); }}>
          {email.senders.map((s) => <option key={s.plugin_id} value={s.plugin_id}>{s.title}</option>)}
        </select>
        <p id="email-sender-about" className="text-xs text-gray-500">{sender?.description}</p>
      </div>

      {sender && (
        <div className="space-y-4">
          {main.map(field)}
          {advanced.length > 0 && (
            <details>
              <summary className="cursor-pointer select-none text-sm text-gray-500 hover:text-gray-300">Advanced</summary>
              <div className="mt-2 space-y-4">{advanced.map(field)}</div>
            </details>
          )}
          <From label="From address" id="email-from-address" type="email" value={address} error={wrong.from_address}
                placeholder="lumiverb@example.com" help="An address you're allowed to send from." onChange={setAddress} />
          <From label="From name" id="email-from-name" type="text" value={name} error={wrong.from_name}
                placeholder="Lumiverb" help="The name people see it's from." onChange={setName} />
        </div>
      )}

      {save.isError && Object.keys(wrong).length === 0 && (
        <p role="alert" className="text-sm text-red-300">{message(save.error)}</p>
      )}
      <button
        type="submit"
        disabled={!changed || save.isPending}
        className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
      >
        {save.isPending ? "Saving…" : "Save"}
      </button>
    </form>
  );
}

function From({ label, id, type, value, error, placeholder, help, onChange }: {
  label: string;
  id: string;
  type: "email" | "text";
  value: string;
  error?: string;
  placeholder: string;
  help: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm text-gray-300">{label}</label>
      <input id={id} type={type} className={inputClass} value={value} placeholder={placeholder} autoComplete="off"
             aria-describedby={`${id}-about`} aria-invalid={error ? true : undefined}
             onChange={(e) => onChange(e.target.value)} />
      <div id={`${id}-about`}>
        <p className="text-xs text-gray-500">{help}</p>
        {error && <p role="alert" className="text-xs text-red-300">{error}</p>}
      </div>
    </div>
  );
}
