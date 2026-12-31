import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  addMachine,
  connectMachine,
  getAiSettings,
  getCurrentUser,
  getTenantSettings,
  removeMachine,
  setJobModel,
  tryMachine,
  updateMachine,
  updateTenantSettings,
  type AiJob,
  type AiMachine,
  type AiSettings,
  type MachineFields,
  type MachineTry,
} from "../../api/client";
import { ModelLicense } from "../../components/ModelLicense";
import { AI_PRESETS, CUSTOM, meantUrl, presetOf } from "../../lib/aiPresets";
import { AI_WORKER_GUIDE, OLLAMA_GUIDE } from "../../lib/guides";
import { AI_QUERY_KEY, waitsForLicense } from "../../lib/aiSettings";

const inputClass =
  "w-full rounded-md border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100 disabled:opacity-50";
const buttonClass =
  "rounded-md px-4 py-2 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50";
const linkClass = "text-sm text-indigo-300 hover:text-indigo-200 disabled:opacity-50";

/** The README's how-to: Ollama and the model to pull, for descriptions & text. */
function OllamaGuide({ children = "How to set up Ollama" }: { children?: string }) {
  return (
    <a href={OLLAMA_GUIDE} target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
      {children}
    </a>
  );
}

/** "3 minutes ago", for when a machine was last checked. */
export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "";
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  return new Date(iso).toLocaleString();
}

function day(at: string | null): string {
  return at ? new Date(at).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "";
}

/** A job that has a model but can't run: no machine does it, or none doing it is online. One waiting for its model's
 * license isn't down: that's a choice, shown on its own. */
function jobDown(ai: AiSettings, job: AiJob): boolean {
  if (!job.model || waitsForLicense(job)) return false;
  if (job.machines === 0) return true;
  const doing = ai.machines.filter((m) => m.enabled && m.jobs.includes(job.job));
  return job.offering === 0 && doing.some((m) => m.status);
}

/** Whether Settings should flag the AI page: a job can't run, or a machine doing one is offline. */
export function aiHasProblem(ai: AiSettings | undefined): boolean {
  if (!ai) return false;
  return (
    ai.jobs.some((j) => jobDown(ai, j)) ||
    ai.machines.some((m) => m.enabled && m.jobs.length > 0 && m.status !== null && !m.status.online)
  );
}

function message(error: unknown): string {
  return error instanceof ApiError ? error.message : "Couldn't reach the server. Try again.";
}

/** Account-wide: the GPU machines AI work runs on, and each job's model. Admins change them. */
export default function AiSection() {
  const { data: user } = useQuery({ queryKey: ["settings", "me"], queryFn: getCurrentUser });
  const { data: ai, isLoading } = useQuery({ queryKey: AI_QUERY_KEY, queryFn: getAiSettings, refetchInterval: 30_000 });
  const [adding, setAdding] = useState(false);
  // The model a job had before an admin changed it here: what it made is now stale.
  const [replaced, setReplaced] = useState<{ label: string; model: string; kept: boolean } | null>(null);
  if (isLoading || !ai) {
    return <div className="h-32 rounded-lg border border-gray-700/50 bg-gray-900/50 animate-pulse" />;
  }
  const admin = user?.role === "admin";
  return (
    <div className="rounded-lg border border-gray-700/50 bg-gray-900/50 p-6 space-y-6">
      <div>
        <h2 className="text-lg font-semibold text-gray-100">AI</h2>
        <p className="mt-1 text-sm text-gray-400">
          The GPU machines that write descriptions, read text in images, describe video scenes and transcribe
          speech: any OpenAI-compatible endpoint, such as Ollama for descriptions (
          <OllamaGuide>how to set it up</OllamaGuide>) or speaches for transcripts, and the worker&apos;s own
          Whisper. Work is spread across the machines that are online.
        </p>
      </div>

      {ai.jobs.map((job) => (
        <JobBanner key={job.job} ai={ai} job={job} />
      ))}
      {ai.jobs.filter((job) => job.license).map((job) => (
        <ModelLicense key={job.job} job={job}>
          <p>
            Until then no new faces are found. Those already found, and their names, stay.
            {admin && (
              <>
                {" "}Don&apos;t want faces? Turn them off in{" "}
                <Link to="/settings/processing" className="underline hover:opacity-80">Settings → Processing</Link>.
              </>
            )}
          </p>
        </ModelLicense>
      ))}

      <section className="space-y-3" aria-labelledby="ai-machines">
        <div className="flex items-center justify-between gap-3">
          <h3 id="ai-machines" className="text-sm font-semibold uppercase tracking-wide text-gray-400">
            Machines
          </h3>
          {admin && !adding && (
            <button type="button" className={linkClass} onClick={() => setAdding(true)}>
              Add machine
            </button>
          )}
        </div>
        {ai.machines.length === 0 && !adding && <p className="text-sm text-gray-500">No machines yet.</p>}
        <ul className="space-y-3">
          {ai.machines.map((m) => (
            <MachineRow key={m.machine_id} ai={ai} machine={m} admin={admin} />
          ))}
        </ul>
        {adding && <MachineForm ai={ai} onDone={() => setAdding(false)} />}
      </section>

      <section className="space-y-3" aria-labelledby="ai-models">
        <h3 id="ai-models" className="text-sm font-semibold uppercase tracking-wide text-gray-400">
          Models
        </h3>
        <p className="text-sm text-gray-500">One per job. Every machine doing a job must offer its model.</p>
        {ai.jobs.map((job) => (
          <JobModel
            key={`${job.job}|${job.model}`}
            job={job}
            admin={admin}
            onChanged={(old, kept) => setReplaced(old ? { label: job.label, model: old, kept } : null)}
          />
        ))}
        {replaced && (
          <p role="status" className={`text-sm ${replaced.kept ? "text-gray-400" : "text-amber-200"}`}>
            {replaced.kept
              ? `What ${replaced.label.toLowerCase()} made with ${replaced.model} stays as it is: the new model is for new files. Remake it whenever you like in `
              : `What ${replaced.label.toLowerCase()} made with ${replaced.model} is being remade, after everything else. Follow it, or stop it, in `}
            <Link to="/settings/processing" className="text-indigo-300 underline hover:text-indigo-200">
              Processing
            </Link>
            .
          </p>
        )}
      </section>

      <AssistedSearch admin={admin} />
      {!admin && <p className="text-sm text-gray-500">Only admins can change these.</p>}
    </div>
  );
}

/** Whether searches may ask the machine describing photos about their words (AI-assisted search): off, every search
 * is local, free and without AI; on, a search with its AI switch on may ask, once a word. */
function AssistedSearch({ admin }: { admin: boolean }) {
  const queryClient = useQueryClient();
  const { data: settings } = useQuery({ queryKey: ["tenant-settings"], queryFn: getTenantSettings, staleTime: 60_000 });
  const save = useMutation({
    mutationFn: (on: boolean) => updateTenantSettings({ assisted_search: on }),
    onSuccess: (saved) => queryClient.setQueryData(["tenant-settings"], saved),
  });
  return (
    <section className="space-y-2" aria-labelledby="ai-search">
      <h3 id="ai-search" className="text-sm font-semibold uppercase tracking-wide text-gray-400">
        Search
      </h3>
      <label className="flex items-start gap-2 text-sm text-gray-300">
        <input
          type="checkbox"
          className="mt-1"
          checked={settings?.assisted_search === true}
          disabled={!admin || !settings || save.isPending}
          onChange={(e) => save.mutate(e.target.checked)}
        />
        <span>
          Let searches use the machine that describes photos (AI-assisted search). With the <strong>AI</strong>{" "}
          switch on beside the search box, a word naming a kind of thing is searched with the things of that kind
          the machine lists: <em>snacks</em> finds popcorn, chips and churros. Each word is asked about once and the
          answer kept, so a word costs one request. Off, every search is local: free, and no AI.
        </span>
      </label>
      {save.isError && <p role="alert" className="text-sm text-red-400">{message(save.error)}</p>}
    </section>
  );
}

function JobBanner({ ai, job }: { ai: AiSettings; job: AiJob }) {
  if (!job.model) {
    return (
      <div role="status" className="rounded-md border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-200">
        {job.label} {job.label.endsWith("s") || job.label.includes("&") ? "are" : "is"} off: no model is chosen.
        {job.job === "vision" && (
          <>
            {" "}
            <OllamaGuide />
          </>
        )}
      </div>
    );
  }
  if (!jobDown(ai, job)) return null;
  return (
    <div role="alert" className="rounded-md border border-red-500/60 bg-red-500/15 px-4 py-3 text-sm text-red-100">
      <p className="font-semibold text-red-200">{job.label}: paused</p>
      <p className="mt-1">
        {job.machines === 0
          ? `No machine does ${job.label.toLowerCase()}. Add one, or give the job to a machine.`
          : `No machine doing ${job.label.toLowerCase()} is online. Each machine below says why.`}
        {job.job === "vision" && job.machines === 0 && (
          <>
            {" "}
            <OllamaGuide />
          </>
        )}
      </p>
      <p className="mt-1 text-red-200/80">The work waits until it's fixed; no clip is marked as failed for it.</p>
    </div>
  );
}

function MachineStatusLine({ machine }: { machine: AiMachine }) {
  const { status } = machine;
  if (!machine.enabled) return <p className="text-sm text-gray-500">Turned off: gets no work.</p>;
  if (!status) return <p role="status" className="text-sm text-gray-400">Not checked yet.</p>;
  if (status.online) {
    return (
      <p role="status" className="text-sm text-emerald-300">
        Online · checked {ago(status.checked_at)}
      </p>
    );
  }
  return (
    <p role="alert" className="text-sm text-red-300">
      Offline: {status.error} · checked {ago(status.checked_at)}
    </p>
  );
}

/** A machine reached over plain HTTP across the network: its key and what it's sent cross it as they are. One on this
 * computer (localhost) crosses no network. Its address is an account admin's (null for anyone else): none, no mark. */
function unencrypted(machine: AiMachine): boolean {
  const address = machine.api_url;
  if (machine.built_in || !address || !/^http:\/\//i.test(address)) return false;
  let host: string;
  try {
    host = new URL(address).hostname.replace(/^\[|\]$/g, "");
  } catch {
    return true;
  }
  return !(host === "localhost" || host === "::1" || host.startsWith("127."));
}

/** Lumiverb's AI worker: the one kind of machine besides the built-in one doing visual search and faces. */
function aiWorker(machine: AiMachine): boolean {
  return !machine.built_in && machine.jobs.some((j) => j === "clip" || j === "faces");
}

function Unencrypted({ worker }: { worker: boolean }) {
  return (
    <p className="text-xs text-amber-300">
      Unencrypted (http://): its key and what it&apos;s sent cross the network as they are.
      {worker && (
        <>
          {" "}
          Lumiverb&apos;s AI worker serves HTTPS from this version: update it there and start it with --https (a
          Mac&apos;s service: --install --https), then Edit this machine, change its address to https:// and give the
          certificate fingerprint the worker prints.{" "}
          <a href={AI_WORKER_GUIDE} target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
            How to
          </a>
        </>
      )}
    </p>
  );
}

function MachineRow({ ai, machine, admin }: { ai: AiSettings; machine: AiMachine; admin: boolean }) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const labels = ai.jobs.filter((j) => machine.jobs.includes(j.job)).map((j) => j.label);
  const remove = useMutation({
    mutationFn: () => removeMachine(machine.machine_id),
    onMutate: () => setProblem(null),
    onSuccess: (next) => queryClient.setQueryData(AI_QUERY_KEY, next),
    onError: (e) => setProblem(message(e)),
  });
  const offline = machine.enabled && machine.jobs.length > 0 && machine.status && !machine.status.online;
  // A Test: what it answered to what descriptions & text's work sends (MachineTried).
  const vision = ai.jobs.find((j) => j.job === "vision");
  const test = useMutation({ mutationFn: () => tryMachine(machine.machine_id), onMutate: () => setProblem(null),
                             onError: (e) => setProblem(message(e)) });

  if (editing) {
    return (
      <li>
        <MachineForm ai={ai} machine={machine} onDone={() => setEditing(false)} />
      </li>
    );
  }
  return (
    <li
      className={`rounded-md border px-4 py-3 space-y-1 ${
        offline ? "border-red-500/60 bg-red-500/10" : "border-gray-700/60 bg-gray-950/40"
      }`}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <p className="font-medium text-gray-100">{machine.name}</p>
        {admin && (
          <span className="flex gap-3">
            <button type="button" className={linkClass} aria-label={`Edit ${machine.name}`} onClick={() => setEditing(true)}>
              Edit
            </button>
            {!machine.built_in && (
              <button
                type="button"
                className={linkClass}
                aria-label={`Test ${machine.name}`}
                title={vision?.model ? `Send it a picture and a video's scenes with ${vision.model}` :
                  "Choose a model for descriptions & text first"}
                disabled={test.isPending || !vision?.model}
                onClick={() => test.mutate()}
              >
                {test.isPending ? "Testing…" : "Test"}
              </button>
            )}
            {!machine.built_in && (
              <button
                type="button"
                className="text-sm text-red-300 hover:text-red-200 disabled:opacity-50"
                aria-label={`Remove ${machine.name}`}
                disabled={remove.isPending}
                onClick={() => remove.mutate()}
              >
                Remove
              </button>
            )}
          </span>
        )}
      </div>
      {machine.built_in ? (
        <p className="text-xs text-gray-400">Whisper on the worker&apos;s own computer</p>
      ) : (
        // Its address is an account admin's: anyone else gets null, and no line for it.
        machine.api_url && <p className="break-all font-mono text-xs text-gray-400">{machine.api_url}</p>
      )}
      {machine.fingerprint && (
        <p className="break-all text-xs text-gray-500">
          Its certificate: <span className="font-mono">{machine.fingerprint}</span>
        </p>
      )}
      {unencrypted(machine) && <Unencrypted worker={aiWorker(machine)} />}
      <p className="text-sm text-gray-300">
        {labels.length ? `Does: ${labels.join(", ")}` : "Does nothing yet"} · {machine.at_once} at once
        {machine.shares_gpu && " · video work comes first on its GPU"}
      </p>
      <MachineStatusLine machine={machine} />
      {test.data && <TestResults tried={test.data} />}
      {problem && (
        <p role="alert" className="text-sm text-red-300">
          {problem}
        </p>
      )}
    </li>
  );
}

/** What a Test came back with: for each request, how it did (its room used, how long it took) or why it wouldn't
 * do, and its answer. */
function TestResults({ tried }: { tried: MachineTry }) {
  return (
    <div aria-label={`Test of ${tried.machine}`} className="space-y-2 rounded border border-gray-700/60 p-2 text-sm">
      <p className="text-xs text-gray-400">
        Sent {tried.sent}, with {tried.model}.
      </p>
      <ul className="space-y-2">
        {tried.tries.map((t) => (
          <li key={t.titles.join()} className="space-y-0.5">
            <p className="text-gray-200">{t.titles.join(", ")}</p>
            <p role={t.problem ? "alert" : "status"} className={t.problem ? "text-amber-300" : "text-emerald-300"}>
              {t.problem || "Answered as the work needs it"}
              {` · ${t.seconds.toLocaleString()} s`}
              {t.tokens && ` · ${t.tokens.answer.toLocaleString()} of ${t.limit.toLocaleString()} tokens`}
            </p>
            {t.answer && (
              <details>
                <summary className="cursor-pointer text-xs text-gray-400">Its answer</summary>
                <pre className="whitespace-pre-wrap break-words text-xs text-gray-300">{t.answer}</pre>
              </details>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Add a machine, or change one. Connect asks it which models it offers and,
 * for a new machine, gives it the jobs whose model it offers. The built-in
 * machine has no URL or key, and does only the jobs it can. */
function MachineForm({ ai, machine, onDone }: { ai: AiSettings; machine?: AiMachine; onDone: () => void }) {
  const queryClient = useQueryClient();
  const builtIn = !!machine?.built_in;
  const [name, setName] = useState(machine?.name ?? "");
  const [url, setUrl] = useState(machine?.api_url ?? "");
  const [key, setKey] = useState("");
  const [forgetKey, setForgetKey] = useState(false);
  const [fingerprint, setFingerprint] = useState(machine?.fingerprint ?? "");
  const [jobs, setJobs] = useState<string[]>(machine?.jobs ?? []);
  // Jobs picked by hand: Connect leaves them as they are.
  const [picked, setPicked] = useState(!!machine);
  const [atOnce, setAtOnce] = useState(machine?.at_once ?? 2);
  const [enabled, setEnabled] = useState(machine?.enabled ?? true);
  const [sharesGpu, setSharesGpu] = useState(machine?.shares_gpu ?? false);
  // What it offered at the last Connect; null until connected (again).
  const [models, setModels] = useState<string[] | null>(null);
  // Why Connect or Save couldn't, said by the button pressed: on a phone the other one is off the screen.
  const [problem, setProblem] = useState<{ of: "connect" | "save"; why: string } | null>(null);
  const meant = problem?.of === "connect" ? meantUrl(url) : null;
  // Where a new machine is (lib/aiPresets.ts): it fills in the URL and a name, and says what to know.
  const [kind, setKind] = useState(CUSTOM);
  const preset = presetOf(kind);

  const trimmed = url.trim().replace(/\/+$/, "");
  const sameUrl = !!machine && trimmed === machine.api_url;
  // The same address over HTTPS (an AI worker switched to it): its saved key goes along, as it's the same machine.
  const saved = machine?.api_url ?? "";  // an account admin's form: the address is theirs to read
  const keyKept = sameUrl || (saved.startsWith("http://") && trimmed === `https://${saved.slice("http://".length)}`);
  // A key typed now; "" to save none; undefined keeps the saved one.
  const keyToSend = key ? key : forgetKey ? "" : machine ? undefined : "";
  // An https machine's certificate: the only one taken from it ("" none). An http one has none to send.
  const https = /^https:\/\//i.test(url.trim());
  const fingerprintToSend = https ? fingerprint.trim() : undefined;
  const pinChanged = !!machine && https && fingerprint.trim() !== (machine.fingerprint ?? "");
  const moved = !builtIn && (!machine || !sameUrl || keyToSend !== undefined || pinChanged);
  // The jobs it can be given: the built-in machine's own, or any.
  const doable = ai.jobs.filter((j) => !builtIn || j.built_in);
  const edited = () => {
    setModels(null);
    setProblem(null);
  };

  const connect = useMutation({
    mutationFn: () =>
      connectMachine({ api_url: url.trim(), api_key: keyToSend, machine_id: keyKept ? machine?.machine_id : undefined,
                       ...(fingerprintToSend !== undefined && { fingerprint: fingerprintToSend }) }),
    onMutate: () => setProblem(null),
    onSuccess: (offered) => {
      setModels(offered);
      // A new machine does the jobs whose model it offers, until jobs are picked by
      // hand. One that offers none of them may be the first for a job only servers
      // do, with no model or machine yet: it's given those. (Nothing doing
      // transcripts means the built-in was turned off on purpose.)
      const matched = ai.jobs.filter((j) => j.model && offered.includes(j.model));
      const first = (j: AiJob) =>
        !j.model && !j.built_in && !ai.machines.some((m) => m.enabled && m.jobs.includes(j.job));
      if (!picked) setJobs((matched.length ? matched : ai.jobs.filter(first)).map((j) => j.job));
    },
    onError: (e) => {
      setModels(null);
      setProblem({ of: "connect", why: message(e) });
    },
  });

  const save = useMutation({
    mutationFn: () => {
      if (builtIn && machine) {
        return updateMachine(machine.machine_id, { name: name.trim(), jobs, at_once: atOnce, enabled });
      }
      const fields: MachineFields = { name: name.trim(), api_url: url.trim(), jobs, at_once: atOnce, enabled,
                                      shares_gpu: sharesGpu };
      if (keyToSend !== undefined) fields.api_key = keyToSend;
      if (fingerprintToSend !== undefined) fields.fingerprint = fingerprintToSend;
      return machine ? updateMachine(machine.machine_id, fields) : addMachine(fields);
    },
    onMutate: () => setProblem(null),
    onSuccess: (next) => {
      queryClient.setQueryData(AI_QUERY_KEY, next);
      onDone();
    },
    onError: (e) => setProblem({ of: "save", why: message(e) }),
  });

  // A job whose model this machine doesn't offer can't be given to it.
  const missing = (job: AiJob) => !!models && !!job.model && !models.includes(job.model);
  const canSave = !!name.trim() && (builtIn || !!url.trim()) && (!moved || !!models) && !jobs.some((j) => {
    const job = ai.jobs.find((x) => x.job === j);
    return job ? missing(job) : false;
  }) && !save.isPending;
  const title = machine ? `Edit ${machine.name}` : "Add a machine";

  return (
    <form
      aria-label={title}
      className="space-y-4 rounded-md border border-indigo-500/40 bg-gray-950/60 p-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (canSave) save.mutate();
      }}
    >
      <p className="font-medium text-gray-100">{title}</p>
      {!machine && (
        <div className="space-y-1">
          <label className="block space-y-1 text-sm text-gray-300">
            <span>Where</span>
            <select
              aria-label="Where"
              value={kind}
              className={inputClass}
              onChange={(e) => {
                const next = presetOf(e.target.value);
                setKind(next.id);
                if (next.id !== CUSTOM) {
                  setUrl(next.url);
                  if (!name.trim() || AI_PRESETS.some((p) => p.name && p.name === name.trim())) setName(next.name);
                }
                edited();
              }}
            >
              {AI_PRESETS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
          {kind !== CUSTOM && (
            <ul aria-label={`About ${preset.label}`} className="space-y-0.5 text-xs text-gray-400">
              <li>{preset.keyFrom ? `Needs an API key: ${preset.keyFrom}.` : "Needs no key."}</li>
              {preset.model && (
                <li>
                  Works for descriptions &amp; text: {preset.model} (chosen under Models once it&apos;s added).
                </li>
              )}
              {preset.note && <li>{preset.note}</li>}
            </ul>
          )}
        </div>
      )}
      <label className="block space-y-1 text-sm text-gray-300">
        <span>Name</span>
        <input aria-label="Name" placeholder="Gaming PC" value={name} className={inputClass} onChange={(e) => setName(e.target.value)} />
      </label>
      {!builtIn && (
        <>
          <label className="block space-y-1 text-sm text-gray-300">
            <span>Endpoint URL</span>
            <input
              type="url"
              aria-label="Endpoint URL"
              placeholder="http://localhost:11434/v1"
              value={url}
              className={inputClass}
              onChange={(e) => {
                setUrl(e.target.value);
                edited();
              }}
            />
          </label>
          <label className="block space-y-1 text-sm text-gray-300">
            <span>API key (optional)</span>
            <input
              type="password"
              aria-label="API key"
              autoComplete="off"
              placeholder={machine?.has_key && keyKept && !forgetKey ? "Saved — leave blank to keep it" : "None"}
              value={key}
              className={inputClass}
              onChange={(e) => {
                setKey(e.target.value);
                edited();
              }}
            />
          </label>
          {machine?.has_key && machine.key_readable === false && keyKept && !key && (
            <p className="text-sm text-amber-300">
              Its saved key can&apos;t be read on this server (it was saved on another, before a backup was restored
              here): enter it again.
            </p>
          )}
          {machine?.has_key && keyKept && !key && (
            <label className="flex items-center gap-2 text-sm text-gray-300">
              <input
                type="checkbox"
                checked={forgetKey}
                onChange={(e) => {
                  setForgetKey(e.target.checked);
                  edited();
                }}
              />
              Remove the saved key
            </label>
          )}
          {https && (
            <label className="block space-y-1 text-sm text-gray-300">
              <span>Certificate fingerprint</span>
              <input
                aria-label="Certificate fingerprint"
                autoComplete="off"
                spellCheck={false}
                placeholder="None: a certificate a trusted authority signed"
                value={fingerprint}
                className={`${inputClass} font-mono`}
                onChange={(e) => {
                  setFingerprint(e.target.value);
                  edited();
                }}
              />
              <span className="block text-xs text-gray-500">
                For Lumiverb&apos;s AI worker, or another machine whose certificate no public authority signed: the
                SHA-256 fingerprint it prints when it starts. Lumiverb then takes that certificate from it and no
                other. Leave it empty for a cloud service.
              </span>
            </label>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={!url.trim() || connect.isPending}
              className={`${buttonClass} bg-gray-700 text-gray-100 hover:bg-gray-600`}
              onClick={() => connect.mutate()}
            >
              {connect.isPending ? "Connecting…" : "Connect"}
            </button>
            {models && (
              <span role="status" className="text-sm text-emerald-300">
                Connected: offers {models.join(", ")}
              </span>
            )}
            {models && preset.model && !models.includes(preset.model) && (
              <span className="text-sm text-amber-300">It doesn&apos;t list {preset.model}: pick another under Models.</span>
            )}
            {!models && moved && problem?.of !== "connect" && (
              <span className="text-sm text-gray-500">Connect to check it before saving.</span>
            )}
          </div>
          {problem?.of === "connect" && (
            <div role="alert" className="space-y-1 text-sm text-red-300">
              <p className="break-words">{problem.why}</p>
              {meant && (
                <p>
                  Did you mean{" "}
                  <button
                    type="button"
                    className="break-all underline hover:text-red-200"
                    onClick={() => {
                      setUrl(meant);
                      edited();
                    }}
                  >
                    {meant}
                  </button>
                  ?
                </p>
              )}
            </div>
          )}
        </>
      )}

      <fieldset className="space-y-2">
        <legend className="text-sm text-gray-300">Does</legend>
        {doable.map((job) => (
          <label key={job.job} className="flex items-center gap-2 text-sm text-gray-200">
            <input
              type="checkbox"
              checked={jobs.includes(job.job)}
              onChange={(e) => {
                setPicked(true);
                setJobs(e.target.checked ? [...jobs, job.job] : jobs.filter((j) => j !== job.job));
              }}
            />
            {job.label}
            {job.model && <span className="text-gray-500">({job.model})</span>}
            {missing(job) && jobs.includes(job.job) && (
              <span role="alert" className="text-red-300">
                It doesn't offer {job.model}.
              </span>
            )}
          </label>
        ))}
      </fieldset>
      <label className="block space-y-1 text-sm text-gray-300">
        <span>Requests at once</span>
        <input
          type="number"
          aria-label="Requests at once"
          min={1}
          max={32}
          value={atOnce}
          className={`${inputClass} max-w-32`}
          onChange={(e) => setAtOnce(Math.max(1, Math.min(32, Number(e.target.value) || 1)))}
        />
        <span className="block text-xs text-gray-500">
          How many it works on together (images to describe, clips to transcribe); more needs more GPU memory.
        </span>
      </label>
      {!builtIn && (
        <label className="flex items-start gap-2 text-sm text-gray-300">
          <input type="checkbox" className="mt-1" checked={sharesGpu} onChange={(e) => setSharesGpu(e.target.checked)} />
          <span>
            Shares the GPU with video work here
            <span className="block text-xs text-gray-500">
              It runs on the server Lumiverb decodes video on. While video is decoded there, it gets fewer requests,
              so previews and analysis copies come first.
            </span>
          </span>
        </label>
      )}
      {machine && (
        <label className="flex items-center gap-2 text-sm text-gray-300">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Use this machine
        </label>
      )}
      {problem?.of === "save" && (
        <p role="alert" className="text-sm text-red-300">
          {problem.why}
        </p>
      )}
      <div className="flex flex-wrap gap-3">
        <button type="submit" disabled={!canSave} className={`${buttonClass} bg-indigo-600 text-white hover:bg-indigo-500`}>
          {save.isPending ? "Saving…" : machine ? "Save" : "Add"}
        </button>
        <button type="button" className={`${buttonClass} text-gray-300 hover:bg-gray-800`} onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function JobModel({
  job,
  admin,
  onChanged,
}: {
  job: AiJob;
  admin: boolean;
  /** The model it had, when an admin changed it to another one here. */
  // The model it replaced, and whether what that one made stays as it is (new files only).
  onChanged: (old: string | null, kept: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const [changing, setChanging] = useState(false);
  const [model, setModel] = useState(job.model);
  const [problem, setProblem] = useState<string | null>(null);
  // 409 redo_on_change: the API asks what becomes of what the old model made (ADR-018 decision 6).
  const [redoing, setRedoing] = useState<{ message: string; next: string; clips: number } | null>(null);
  // What the machines doing it offer (the server says).
  const offered = job.choices;
  const save = useMutation({
    mutationFn: ({ next, redo }: { next: string; redo?: boolean }) => setJobModel(job.job, next, redo),
    onMutate: () => {
      setProblem(null);
      setRedoing(null);
    },
    onSuccess: (next, { next: chosen, redo }) => {
      onChanged(job.model && chosen && chosen !== job.model ? job.model : null, redo === false);
      queryClient.setQueryData(AI_QUERY_KEY, next);
      setChanging(false);
    },
    onError: (e, { next }) => {
      if (e instanceof ApiError && e.code === "redo_on_change") {
        setRedoing({ message: e.message, next, clips: Number(e.details?.clips ?? 0) });
      } else if (e instanceof ApiError && e.code === "model_not_offered") {
        const machines = (e.details?.machines as { name: string; models: string[]; error: string }[] | undefined) ?? [];
        setProblem(
          `${e.message} ` +
            machines.map((m) => `${m.name}: ${m.error || (m.models.length ? m.models.join(", ") : "no models")}`).join("; "),
        );
      } else setProblem(message(e));
    },
  });
  return (
    <div className="rounded-md border border-gray-700/60 bg-gray-950/40 px-4 py-3 space-y-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <p className="text-sm text-gray-200">
          <span className="font-medium">{job.label}:</span> {job.model || "off"}
          {job.model && (
            <span className="ml-2 text-gray-400">
              offered by {job.offering} of {job.machines} machine{job.machines === 1 ? "" : "s"}
            </span>
          )}
        </p>
        {admin && !changing && !job.fixed && (
          <button type="button" className={linkClass} aria-label={`Change the model for ${job.label}`} onClick={() => setChanging(true)}>
            Change
          </button>
        )}
      </div>
      {job.fixed && <p className="text-xs text-gray-500">{job.fixed}</p>}
      {job.license?.accepted && (
        <p className="text-xs text-gray-500">
          {job.license.title} accepted {day(job.license.accepted_at)}
          {job.license.accepted_by && ` by ${job.license.accepted_by}`}.{" "}
          {job.license.links.map((link) => (
            <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer" className="underline hover:text-gray-300">
              {link.label}
            </a>
          ))}
        </p>
      )}
      {changing && (
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (model && model !== job.model) save.mutate({ next: model });
          }}
        >
          <select aria-label={`Model for ${job.label}`} value={model} className={inputClass} onChange={(e) => {
              setModel(e.target.value);
              setRedoing(null);  // the question was about another choice
            }}>
            <option value="" disabled>
              {offered.length ? "Pick a model…" : "No machine doing it has been checked yet"}
            </option>
            {offered.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
          {job.model && model && model !== job.model && !redoing && (
            <p className="text-sm text-gray-400">
              Saving asks about what {job.model} made: {model} for new files only, or remake that too, after
              everything else.
            </p>
          )}
          {problem && (
            <p role="alert" className="text-sm text-red-300">
              {problem}
            </p>
          )}
          {redoing && (
            <div role="alert" className="space-y-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2">
              <p className="text-sm text-amber-100">{redoing.message}</p>
              <div className="flex flex-wrap gap-3">
                <button
                  type="button"
                  disabled={save.isPending}
                  className={`${buttonClass} bg-amber-600 text-white hover:bg-amber-500`}
                  onClick={() => save.mutate({ next: redoing.next, redo: false })}
                >
                  New files only
                </button>
                <button
                  type="button"
                  disabled={save.isPending}
                  className={`${buttonClass} text-amber-100 hover:bg-amber-500/20`}
                  onClick={() => save.mutate({ next: redoing.next, redo: true })}
                >
                  {`Also remake ${redoing.clips.toLocaleString()} clip${redoing.clips === 1 ? "" : "s"}`}
                </button>
              </div>
            </div>
          )}
          <div className="flex flex-wrap gap-3">
            <button
              type="submit"
              disabled={!model || model === job.model || save.isPending}
              className={`${buttonClass} bg-indigo-600 text-white hover:bg-indigo-500`}
            >
              {save.isPending ? "Saving…" : "Save"}
            </button>
            {job.model && (
              <button type="button" disabled={save.isPending} className={`${buttonClass} text-gray-300 hover:bg-gray-800`} onClick={() => save.mutate({ next: "" })}>
                Turn off {job.label.toLowerCase()}
              </button>
            )}
            <button
              type="button"
              className={`${buttonClass} text-gray-300 hover:bg-gray-800`}
              onClick={() => {
                setChanging(false);
                setModel(job.model);
                setProblem(null);
                setRedoing(null);
              }}
            >
              Cancel
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
