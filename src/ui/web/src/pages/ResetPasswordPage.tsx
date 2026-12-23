import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { FormEvent } from "react";
import { useLinkToken } from "../lib/linkToken";

export default function ResetPasswordPage() {
  // Out of the address bar once read; a link pasted in later replaces it (lib/linkToken).
  const token = useLinkToken();
  // The link on the page now: an answer for one it no longer shows says nothing about this one. Set as the page
  // changes, before anything else can run.
  const tokenNow = useRef(token);
  useLayoutEffect(() => {
    tokenNow.current = token;
  }, [token]);

  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [done, setDone] = useState(false);
  // The API keys they made go with the old password (they make new ones).
  const [keysRevoked, setKeysRevoked] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // What a link pasted in since was told (done, or used, or expired) isn't the new one's.
  const [errorFor, setErrorFor] = useState(token);
  if (errorFor !== token) {
    setErrorFor(token);
    setError(null);
    setDone(false);
  }

  const MIN_PASSWORD_LENGTH = 12;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!password || password !== confirm) return;
    if (password.length < MIN_PASSWORD_LENGTH) {
      setError(`Password must be at least ${MIN_PASSWORD_LENGTH} characters`);
      return;
    }

    setLoading(true);
    setError(null);
    const sent = token;
    // An old link's failure isn't the new one's. Its success still stands: that password was set, and it ended that
    // person's other unused links, so a second link of theirs pasted in since no longer works anyway.
    const fail = (message: string) => {
      if (tokenNow.current === sent) setError(message);
    };

    try {
      const res = await fetch("/v1/auth/reset-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token, password }),
      });
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        setKeysRevoked(typeof data.api_keys_revoked === "number" ? data.api_keys_revoked : 0);
        setDone(true);
      } else if (res.status === 400) {
        fail("This reset link is invalid, expired, or already used.");
      } else {
        fail("Could not reach server");
      }
    } catch {
      fail("Could not reach server");
    } finally {
      setLoading(false);
    }
  }

  if (!token) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-gray-950">
        <div className="w-full max-w-sm rounded-xl border border-gray-800 bg-gray-900 p-8 shadow-xl text-center">
          <p className="text-sm text-gray-300">
            This link is missing its last part. Copy the whole link from the email, or ask for a new one.
          </p>
          <Link to="/forgot-password" className="mt-4 block text-sm text-indigo-400 hover:text-indigo-300">
            Request a new link
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-gray-950">
      <div className="w-full max-w-sm rounded-xl border border-gray-800 bg-gray-900 p-8 shadow-xl">
        <div className="mb-8 flex flex-col items-center gap-2">
          <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-indigo-600/20 text-indigo-300">
            <span className="text-2xl font-semibold">Lv</span>
          </div>
          <h1 className="text-xl font-semibold text-gray-100">New password</h1>
        </div>

        {done ? (
          <div className="space-y-4 text-center">
            <p className="text-sm text-gray-300">Password updated. You can now sign in.</p>
            {keysRevoked > 0 && (
              <p className="text-sm text-gray-300">
                {keysRevoked === 1
                  ? "The API key you made was revoked. Make a new one in Settings › API Keys."
                  : `The ${keysRevoked} API keys you made were revoked. Make new ones in Settings › API Keys.`}
              </p>
            )}
            <Link
              to="/login"
              className="block text-sm text-indigo-400 hover:text-indigo-300"
            >
              Sign in
            </Link>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label
                htmlFor="password"
                className="mb-1.5 block text-sm font-medium text-gray-300"
              >
                New password
              </label>
              <input
                id="password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                autoComplete="new-password"
                className="w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-100 placeholder-gray-500 outline-hidden focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
            </div>

            <div>
              <label
                htmlFor="confirm"
                className="mb-1.5 block text-sm font-medium text-gray-300"
              >
                Confirm password
              </label>
              <input
                id="confirm"
                type="password"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                placeholder="••••••••"
                autoComplete="new-password"
                className="w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-100 placeholder-gray-500 outline-hidden focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
            </div>

            {password && confirm && password !== confirm && (
              <p className="text-sm text-red-400">Passwords do not match.</p>
            )}

            {error && (
              <p className="text-sm text-red-400">{error}</p>
            )}

            <button
              type="submit"
              disabled={loading || !password || password !== confirm}
              className="w-full rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-indigo-500 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {loading ? "Saving…" : "Set new password"}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
