import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  ApiError,
  getCurrentUser,
  getPhoneBackup,
  listLibraries,
  listPhones,
  removePhone,
  setPhoneBackup,
  type Phone,
  type PhoneBackup,
} from "../../api/client";
import type { LibraryListItem } from "../../api/types";
import { timeAgo } from "../../lib/format";

export const PHONE_BACKUP_QUERY_KEY = ["phone-backup", "settings"];
export const PHONES_QUERY_KEY = ["phone-backup", "phones"];

const HELP = "https://docs.lumiverb.io/phone-backup.html";
const linkClass = "text-sm text-indigo-300 hover:text-indigo-200";
const inputClass =
  "rounded-md border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100 disabled:opacity-50";

function message(error: unknown): string {
  return error instanceof ApiError ? error.message : "Couldn't reach the server. Try again.";
}

/** Phones add files to it, so this server reads it and nobody sees it signed out. */
function takesPhones(library: LibraryListItem): boolean {
  return library.status === "active" && !library.is_public && (library.reader ?? "server") === "server";
}

/** Where phones back up to, and the phones that do (ADR-027). Server admins who look after the account. */
export default function PhoneBackupSection() {
  const { data: user } = useQuery({ queryKey: ["settings", "me"], queryFn: getCurrentUser });
  const allowed = user?.server_admin === true && user.role === "admin";
  const { data, error } = useQuery({ queryKey: PHONE_BACKUP_QUERY_KEY, queryFn: getPhoneBackup, enabled: allowed });
  const { data: libraries } = useQuery({
    queryKey: ["libraries", false],
    queryFn: () => listLibraries(false),
    enabled: allowed,
  });

  if (user && !allowed) {
    return (
      <Frame>
        <p className="text-sm text-gray-400">Only a server admin sets up phone backup.</p>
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
  if (!data || !libraries) {
    return <div className="h-32 rounded-lg border border-gray-700/50 bg-gray-900/50 animate-pulse" />;
  }
  return (
    <Frame>
      {data.library_id !== null && <Trouble backup={data} />}
      <Choice key={`${data.library_id}-${data.keep_days}`} backup={data} libraries={libraries} />
      {data.library_id !== null && <Phones />}
    </Frame>
  );
}

function Frame({ children }: { children: React.ReactNode }) {
  return (
    <div className="space-y-6 rounded-lg border border-gray-700/50 bg-gray-900/50 p-6">
      <div>
        <h2 className="text-lg font-semibold text-gray-100">Phone backup</h2>
        <p className="mt-1 text-sm text-gray-400">
          Copies the photos and videos on your iPhone here, at full quality.{" "}
          <a href={HELP} target="_blank" rel="noopener noreferrer" className={linkClass}>Help</a>
        </p>
      </div>
      {children}
    </div>
  );
}

/** What keeps phones from backing up now. */
function Trouble({ backup }: { backup: PhoneBackup }) {
  return (
    <>
      {backup.problem && (
        <div role="alert" className="space-y-2 rounded-md border border-red-500/60 bg-red-500/15 px-4 py-3 text-sm text-red-100">
          <p className="font-semibold text-red-200">Phones can&apos;t back up now</p>
          <p>{backup.problem}</p>
        </div>
      )}
      {backup.https === false && (
        <p role="alert" className="text-sm text-amber-300">
          Phones need HTTPS to back up.{" "}
          <Link to="/settings/network" className={linkClass}>Turn it on in Network</Link> ·{" "}
          <a href={`${HELP}#https`} target="_blank" rel="noopener noreferrer" className={linkClass}>Help</a>
        </p>
      )}
    </>
  );
}

function Choice({ backup, libraries }: { backup: PhoneBackup; libraries: LibraryListItem[] }) {
  const queryClient = useQueryClient();
  const [library, setLibrary] = useState(backup.library_id ?? "");
  const [days, setDays] = useState(String(backup.keep_days));
  const save = useMutation({
    mutationFn: setPhoneBackup,
    onSuccess: (saved) => {
      queryClient.setQueryData(PHONE_BACKUP_QUERY_KEY, saved);
      void queryClient.invalidateQueries({ queryKey: PHONES_QUERY_KEY });
    },
  });
  const choices = libraries.filter(takesPhones);
  // The one chosen is shown even when it's in the trash, or can't be used any more: the problem above says why.
  const lost = backup.library_id !== null && !choices.some((l) => l.library_id === backup.library_id);
  const wanted = Number(days);
  const usable = Number.isInteger(wanted) && wanted >= 1;
  const changed = library !== (backup.library_id ?? "") || wanted !== backup.keep_days;

  return (
    <form
      className="space-y-4"
      aria-label="Where phones back up to"
      onSubmit={(e) => {
        e.preventDefault();
        if (changed && usable) save.mutate({ library_id: library || null, keep_days: wanted });
      }}
    >
      <div className="space-y-1">
        <label htmlFor="phone-library" className="block text-sm text-gray-300">Save to</label>
        <select id="phone-library" className={`${inputClass} w-full sm:max-w-80`} value={library} disabled={save.isPending}
                aria-describedby="phone-library-about" onChange={(e) => { setLibrary(e.target.value); save.reset(); }}>
          <option value="">Off</option>
          {lost && <option value={backup.library_id!}>{backup.library_name ?? "A library that's gone"}</option>}
          {choices.map((l) => <option key={l.library_id} value={l.library_id}>{l.name}</option>)}
        </select>
        <p id="phone-library-about" className="text-xs text-gray-500">
          A folder for each month is made in the library&apos;s own folder. Public libraries can&apos;t be chosen.
        </p>
      </div>
      {library && (
        <div className="space-y-1">
          <label htmlFor="phone-days" className="block text-sm text-gray-300">Delete unfinished files after</label>
          <div className="flex items-center gap-2 text-sm text-gray-300">
            <input id="phone-days" type="number" min={1} max={3650} className={`${inputClass} w-24`} value={days}
                   disabled={save.isPending} onChange={(e) => { setDays(e.target.value); save.reset(); }} />
            days
          </div>
          <p className="text-xs text-gray-500">A file that never all arrived. What did arrive is never deleted.</p>
        </div>
      )}
      {save.isError && <p role="alert" className="text-sm text-red-300">{message(save.error)}</p>}
      <button
        type="submit"
        disabled={!changed || !usable || save.isPending}
        className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
      >
        {save.isPending ? "Saving…" : "Save"}
      </button>
    </form>
  );
}

function Phones() {
  const { data: phones, error } = useQuery({
    queryKey: PHONES_QUERY_KEY,
    queryFn: listPhones,
    refetchInterval: 30_000,
  });
  return (
    <section className="space-y-3 border-t border-gray-800 pt-5" aria-label="Phones">
      <h3 className="text-sm font-semibold text-gray-100">Phones</h3>
      {error && !phones && <p role="alert" className="text-sm text-red-300">{message(error)}</p>}
      {phones?.length === 0 && (
        <p className="text-sm text-gray-400">
          None yet. On your iPhone, in the Lumiverb app, open Settings › Backup.
        </p>
      )}
      {phones && phones.length > 0 && (
        <ul className="divide-y divide-gray-800">
          {phones.map((p) => <PhoneRow key={p.phone_id} phone={p} />)}
        </ul>
      )}
    </section>
  );
}

function PhoneRow({ phone }: { phone: Phone }) {
  const queryClient = useQueryClient();
  const [sure, setSure] = useState(false);
  const remove = useMutation({
    mutationFn: () => removePhone(phone.phone_id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: PHONES_QUERY_KEY }),
  });
  const said = [
    `${phone.safe.toLocaleString()} backed up`,
    phone.unfinished > 0 ? `${phone.unfinished.toLocaleString()} on the way` : null,
    phone.last_sent_at ? `last ${timeAgo(phone.last_sent_at)}` : null,
  ].filter(Boolean);
  return (
    <li aria-label={phone.name} className="space-y-2 py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-medium text-gray-100">{phone.name}</p>
          <p className="text-sm text-gray-400">{said.join(" · ")}</p>
          {!phone.has_key && (
            <p className="text-sm text-amber-300">It can&apos;t back up any more. Set it up again on the phone.</p>
          )}
        </div>
        {!sure && (
          <button type="button" onClick={() => setSure(true)}
                  className="rounded-lg border border-gray-700 px-3 py-1 text-sm text-gray-200 hover:border-gray-500">
            Remove
          </button>
        )}
      </div>
      {sure && (
        <div role="alertdialog" aria-label={`Remove ${phone.name}?`}
             className="flex flex-wrap items-center gap-3 text-sm text-amber-100/90">
          <span>It stops backing up. What it sent stays.</span>
          <button type="button" disabled={remove.isPending} onClick={() => remove.mutate()}
                  className="rounded-md bg-red-600 px-3 py-1 text-sm font-medium text-white hover:bg-red-500 disabled:opacity-50">
            Remove
          </button>
          <button type="button" className="text-sm text-gray-400" onClick={() => setSure(false)}>Cancel</button>
        </div>
      )}
      {remove.isError && <p role="alert" className="text-sm text-red-300">{message(remove.error)}</p>}
    </li>
  );
}
