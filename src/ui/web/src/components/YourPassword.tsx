import { useId } from "react";
import { passwordError } from "../lib/passwordError";

/** The signed-in person's own password, asked for again before something that keeps working after they sign out (an
 * API key, a device's): whoever is at the screen shows it's them. `error` is the last try's (passwordError picks its
 * own out of it). */
export default function YourPassword({ value, onChange, error, className = "" }: {
  value: string;
  onChange: (password: string) => void;
  error: unknown;
  className?: string;
}) {
  const id = useId();
  const said = passwordError(error);
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block text-sm font-medium text-gray-300">Your password</label>
      <input
        id={id}
        type="password"
        autoComplete="current-password"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-invalid={said !== null}
        aria-describedby={said ? `${id}-error` : undefined}
        className="w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-100 outline-hidden focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
      />
      {said && <p id={`${id}-error`} role="alert" className="mt-1 text-sm text-red-300">{said}</p>}
    </div>
  );
}
