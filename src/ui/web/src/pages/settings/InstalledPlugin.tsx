import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ApiError, setPluginSettings } from "../../api/client";
import type { Plugin, PluginRunning, PluginSetting } from "../../api/types";
import { PluginField, changedOf, rawsOf, type Raw, type Sent } from "./PluginField";

function firstUp(words: string): string {
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** What Settings › Plug-ins shows of a plug-in the server admin installed (ADR-023), built from its manifest: who
 * made it, what it's doing, its default, what it reads and reaches, and its settings. */
export function InstalledDetails({ plugin, onSaved }: { plugin: Plugin; onSaved: () => void }) {
  const settings = plugin.settings ?? [];
  const account = settings.filter((s) => s.scope === "account");
  const server = settings.filter((s) => s.scope === "server");
  return (
    <div className="space-y-2">
      <MetaLine plugin={plugin} />
      {plugin.running && <RunningLine running={plugin.running} />}
      <DefaultLine plugin={plugin} />
      <WhatItDoes plugin={plugin} />
      {account.length > 0 && (
        <SettingsForm plugin={plugin} settings={account} scope="account" onSaved={onSaved}
                      title="Its settings" />
      )}
      {server.length > 0 && (
        <SettingsForm plugin={plugin} settings={server} scope="server" onSaved={onSaved}
                      title="For the whole server" />
      )}
    </div>
  );
}

function MetaLine({ plugin }: { plugin: Plugin }) {
  return (
    <p className="text-xs text-gray-500">
      Version {plugin.version}
      {plugin.author && <> · by {plugin.author}</>}
      {plugin.homepage && (
        <>
          {" · "}
          <a href={plugin.homepage} target="_blank" rel="noopener noreferrer" className="text-indigo-300 hover:underline">
            About it
          </a>
        </>
      )}
    </p>
  );
}

/** How far, N of M, and a bar: while it prepares, or works in the background. */
function HowFar({ running }: { running: PluginRunning }) {
  const total = running.total ?? null;
  const done = running.done ?? 0;
  if (!total) return null;
  return (
    <div className="h-1.5 w-full max-w-xs overflow-hidden rounded-sm bg-gray-800">
      <div className="h-full bg-indigo-500" style={{ width: `${Math.min(100, (100 * done) / total)}%` }} />
    </div>
  );
}

function ofTotal(running: PluginRunning): string {
  return running.total ? ` (${(running.done ?? 0).toLocaleString()} of ${running.total.toLocaleString()})` : "";
}

/** What the plug-in runner last said of its process. */
export function RunningLine({ running }: { running: PluginRunning }) {
  const why = running.why ? `: ${running.why}` : "";
  switch (running.state) {
    case "ready":
      return (
        <div role="status" className="space-y-1">
          <p className="text-sm text-green-300">
            Running{running.memory_mb != null && <span className="text-gray-500"> · {running.memory_mb} MB of memory</span>}
          </p>
          {running.detail && (
            <>
              <p className="text-sm text-gray-400">{running.detail}{ofTotal(running)}</p>
              <HowFar running={running} />
            </>
          )}
        </div>
      );
    case "starting":
      return <p role="status" className="text-sm text-gray-400">Starting…</p>;
    case "preparing":
      return (
        <div role="status" className="space-y-1">
          <p className="text-sm text-gray-400">
            Getting ready{running.detail ? `: ${running.detail}` : "…"}{ofTotal(running)}
          </p>
          <HowFar running={running} />
        </div>
      );
    case "off":
      return <p role="status" className="text-sm text-gray-500">Not running{why}</p>;
    case "failing":
      return <p role="alert" className="text-sm text-red-300">Not working{why}</p>;
    case "restarting":
      return <p role="status" className="text-sm text-amber-300">Stopped{why}. Starting it again.</p>;
    case "stopped":
      return <p role="alert" className="text-sm text-red-300">Stopped{why}</p>;
    default:
      return <p role="status" className="text-sm text-gray-500">{running.why ?? "Not running"}</p>;
  }
}

function DefaultLine({ plugin }: { plugin: Plugin }) {
  if (plugin.on_by_default == null) return null;
  const byDefault = plugin.on_by_default ? "on" : "off";
  return (
    <p className="text-xs text-gray-500">
      {plugin.follows_default
        ? `${firstUp(byDefault)} by default, for every account that hasn't turned it on or off.`
        : `Turned ${plugin.state === "off" ? "off" : "on"} here; by default it's ${byDefault}.`}
    </p>
  );
}

function WhatItDoes({ plugin }: { plugin: Plugin }) {
  const lines = [
    ...(plugin.reads ?? []).map((r) => `Reads ${r}`),
    ...(plugin.answers ?? []).map(firstUp),
    ...(plugin.downloads ?? []).map((d) => {
      let host = d.url;
      try {
        host = new URL(d.url).hostname;
      } catch {
        // shown as given
      }
      return `Downloads ${d.title} (about ${d.about_mb.toLocaleString()} MB) from ${host}`;
    }),
    plugin.internet ? "Uses the internet" : "Doesn't use the internet",
  ];
  return (
    <details className="text-sm">
      <summary className="cursor-pointer select-none text-gray-400 hover:text-gray-200">What it reads and reaches</summary>
      <ul className="mt-1 list-disc space-y-0.5 pl-5 text-gray-400">
        {lines.map((line) => <li key={line}>{line}</li>)}
      </ul>
    </details>
  );
}

/** A plug-in's settings of one scope, the form built from its schema: each field its type's control, its unit, its
 * help text, and the server's (or the plug-in's) word on what's wrong with it. */
function SettingsForm({ plugin, settings, scope, title, onSaved }: {
  plugin: Plugin;
  settings: PluginSetting[];
  scope: "account" | "server";
  title: string;
  onSaved: () => void;
}) {
  const [raw, setRaw] = useState<Record<string, Raw>>(() => rawsOf(settings));
  const [wrong, setWrong] = useState<Record<string, string>>({});
  const [note, setNote] = useState<string | null>(null);
  // 409 redo_on_change: the API asks what becomes of what the old settings made (ADR-018 decision 6), and the
  // change waits for the answer.
  const [redoing, setRedoing] = useState<{ message: string; sent: Sent } | null>(null);
  const editable = settings.some((s) => s.editable);
  const sent = changedOf(settings, raw);
  const changed = Object.keys(sent).length > 0;
  const save = useMutation({
    mutationFn: ({ sent, redo }: { sent: Sent; redo?: boolean }) =>
      setPluginSettings(plugin.plugin_id, sent, scope, redo),
    onMutate: () => {
      setWrong({});
      setNote(null);
      setRedoing(null);
    },
    onSuccess: (saved) => {
      setRaw(rawsOf((saved.settings ?? []).filter((s) => s.scope === scope)));
      setNote(saved.unchecked ? `Saved. ${saved.unchecked}.` : "Saved.");
      onSaved();
    },
    onError: (e, { sent }) => {
      const errors = e instanceof ApiError ? (e.details?.errors as Record<string, string> | undefined) : undefined;
      if (e instanceof ApiError && e.code === "redo_on_change") setRedoing({ message: e.message, sent });
      else if (errors) setWrong(errors);
      else setNote(e instanceof ApiError ? e.message : "Couldn't reach the server. Try again.");
    },
  });
  const field = (s: PluginSetting) => (
    <PluginField key={s.key} pluginId={plugin.plugin_id} setting={s} raw={raw[s.key]} error={wrong[s.key]}
                 busy={save.isPending} onChange={(v) => setRaw({ ...raw, [s.key]: v })}
                 onClear={() => save.mutate({ sent: { [s.key]: null } })} />
  );
  const main = settings.filter((s) => !s.advanced);
  const advanced = settings.filter((s) => s.advanced);
  return (
    // The server says what's wrong with a value (its schema, or the plug-in), beside its field: not the browser.
    <form
      noValidate
      aria-label={`${plugin.title}: ${title.toLowerCase()}`}
      className="space-y-3 rounded-md border border-gray-800 p-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (changed) save.mutate({ sent });
      }}
    >
      <h4 className="text-sm font-medium text-gray-200">{title}</h4>
      {main.map(field)}
      {advanced.length > 0 && (
        <details>
          <summary className="cursor-pointer select-none text-sm text-gray-500 hover:text-gray-300">Advanced</summary>
          <div className="mt-2 space-y-3">{advanced.map(field)}</div>
        </details>
      )}
      {note && <p role="status" className="text-sm text-gray-400">{note}</p>}
      {redoing && (
        <div role="alert" className="space-y-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
          <p className="text-amber-100">{redoing.message}</p>
          <div className="flex flex-wrap gap-4">
            <button type="button" className="text-indigo-300 hover:underline" disabled={save.isPending}
                    onClick={() => save.mutate({ sent: redoing.sent, redo: false })}>
              New ones only
            </button>
            <button type="button" className="text-indigo-300 hover:underline" disabled={save.isPending}
                    onClick={() => save.mutate({ sent: redoing.sent, redo: true })}>
              Also remake them
            </button>
            <button type="button" className="text-indigo-300 hover:underline" onClick={() => setRedoing(null)}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {editable && (
        <button type="submit" disabled={!changed || save.isPending}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50">
          Save
        </button>
      )}
    </form>
  );
}
