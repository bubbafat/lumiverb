import type { PluginSetting } from "../../api/types";

const inputClass =
  "w-full rounded-md border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100 disabled:opacity-50";

/** What's typed or picked in a setting's field; null for a secret to be cleared. */
export type Raw = string | boolean | null;
export type Sent = Record<string, number | boolean | string | null>;

export function rawOf(s: PluginSetting): Raw {
  if (s.type === "bool") return s.value === true;
  if (s.type === "secret") return "";
  return s.value == null ? "" : String(s.value);
}

export function rawsOf(settings: PluginSetting[]): Record<string, Raw> {
  return Object.fromEntries(settings.map((s) => [s.key, rawOf(s)]));
}

/** A field's value as the API takes it. */
function sentOf(s: PluginSetting, raw: Raw): number | boolean | string | null {
  if (s.type === "bool") return raw === true;
  if (s.type === "int" || s.type === "float") return raw === "" ? (raw as string) : Number(raw);
  return raw;
}

/** What a save sends: the fields that aren't as they were. */
export function changedOf(settings: PluginSetting[], raw: Record<string, Raw>): Sent {
  return Object.fromEntries(
    settings.filter((s) => s.editable && raw[s.key] !== rawOf(s)).map((s) => [s.key, sentOf(s, raw[s.key])]),
  );
}

/** One of a plug-in's settings, built from its schema: its type's control, its unit, its help text, and the server's
 * (or the plug-in's) word on what's wrong with it. */
export function PluginField({ pluginId, setting: s, raw, error, busy, onChange, onClear }: {
  pluginId: string;
  setting: PluginSetting;
  raw: Raw;
  error?: string;
  busy: boolean;
  onChange: (raw: Raw) => void;
  /** A secret's Clear. */
  onClear: () => void;
}) {
  const id = `${pluginId}-${s.key}`;
  const about = `${id}-about`;
  const help = (
    <div id={about}>
      <p className="text-xs text-gray-500">
        {s.help}
        {s.remakes && " Changing it asks what becomes of what it made."}
      </p>
      {error && <p role="alert" className="text-xs text-red-300">{error}</p>}
    </div>
  );
  const common = { id, disabled: !s.editable, "aria-describedby": about, "aria-invalid": error ? true : undefined };
  if (s.type === "bool") {
    return (
      <div className="space-y-0.5">
        <div className="flex items-center gap-2">
          <input {...common} type="checkbox" className="h-4 w-4 accent-indigo-500"
                 checked={raw === true} onChange={(e) => onChange(e.target.checked)} />
          <label htmlFor={id} className="text-sm text-gray-300">{s.label}</label>
        </div>
        {help}
      </div>
    );
  }
  const value = (raw ?? "") as string;
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm text-gray-300">
        {s.label}
        {s.unit && <span className="text-gray-500"> ({s.unit})</span>}
      </label>
      {s.type === "choice" ? (
        <select {...common} className={`${inputClass} sm:max-w-64`} value={value}
                onChange={(e) => onChange(e.target.value)}>
          {s.choices.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select>
      ) : s.type === "int" || s.type === "float" ? (
        <input {...common} type="number" className={`${inputClass} sm:max-w-48`} value={value}
               min={s.minimum ?? undefined} max={s.maximum ?? undefined} step={s.type === "int" ? 1 : "any"}
               onChange={(e) => onChange(e.target.value)} />
      ) : s.type === "secret" ? (
        <div className="flex items-center gap-2">
          <input {...common} type="password" autoComplete="new-password" className={`${inputClass} sm:max-w-64`}
                 value={value}
                 placeholder={raw === null ? "Cleared once you save"
                   : s.set && s.readable === false ? "Can't be read here: enter it again"
                   : s.set ? "Set: type to replace it" : "Not set"}
                 maxLength={s.max_length ?? undefined} onChange={(e) => onChange(e.target.value)} />
          {s.set && s.editable && !s.required && raw !== null && (
            <button type="button" disabled={busy} className="text-sm text-indigo-300 hover:underline" onClick={onClear}>
              Clear
            </button>
          )}
        </div>
      ) : (
        <input {...common} type="text" className={inputClass} value={value}
               maxLength={s.max_length ?? undefined} onChange={(e) => onChange(e.target.value)} />
      )}
      {help}
    </div>
  );
}
