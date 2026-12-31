import { matchPath, Navigate, NavLink, Outlet, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { getAiSettings, getBackups, getCurrentUser, getEmailSettings, getStorageInfo } from "../api/client";
import { AI_QUERY_KEY } from "../lib/aiSettings";
import { aiHasProblem } from "./settings/AiSection";
import { BACKUPS_QUERY_KEY, backupsHaveProblem } from "./settings/BackupsSection";
import { EMAIL_QUERY_KEY, emailHasProblem } from "./settings/EmailSection";
import { STORAGE_QUERY_KEY, storageHasProblem } from "./settings/StorageSection";
import { usePageTitle } from "../lib/pageTitle";

interface NavItem {
  to: string;
  label: string;
  requireEditor?: boolean;
  /** An account admin's. */
  requireAdmin?: boolean;
  /** The install's, not an account's (where previews live, backups). */
  requireServerAdmin?: boolean;
  /** Not a demo session's (trying it as a viewer): a demo server answers none of it from elsewhere. */
  notInDemo?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/settings/account", label: "Account" },
  { to: "/settings/playback", label: "Playback" },
  { to: "/settings/ai", label: "AI", notInDemo: true },
  { to: "/settings/processing", label: "Processing", notInDemo: true },
  { to: "/settings/files", label: "Files" },
  { to: "/settings/links", label: "Links", notInDemo: true },
  { to: "/settings/network", label: "Network", notInDemo: true },
  { to: "/settings/email", label: "Email", requireServerAdmin: true },
  { to: "/settings/backups", label: "Backups", requireServerAdmin: true },
  { to: "/settings/storage", label: "Storage", requireServerAdmin: true },
  { to: "/settings/phone-backup", label: "Phone backup", requireAdmin: true, requireServerAdmin: true },
  { to: "/settings/devices", label: "Devices", requireAdmin: true },
  { to: "/settings/plugins", label: "Plug-ins", requireAdmin: true },
  { to: "/settings/keys", label: "API Keys", requireEditor: true },
];

export default function SettingsPage() {
  usePageTitle("Settings");
  const { data: user, isPending } = useQuery({
    queryKey: ["settings", "me"],
    queryFn: getCurrentUser,
  });

  // The worker couldn't use the vision model: flag the AI page until it's fixed.
  const demo = user?.demo === true;
  const { data: ai } = useQuery({ queryKey: AI_QUERY_KEY, queryFn: getAiSettings, enabled: user !== undefined && !demo });
  const aiProblem = aiHasProblem(ai);
  const isServerAdmin = user?.server_admin === true;
  const { data: backups } = useQuery({ queryKey: BACKUPS_QUERY_KEY, queryFn: getBackups, enabled: isServerAdmin });
  const backupsProblem = backupsHaveProblem(backups);
  const { data: storage } = useQuery({ queryKey: STORAGE_QUERY_KEY, queryFn: getStorageInfo, enabled: isServerAdmin });
  const storageProblem = storageHasProblem(storage);
  const { data: email } = useQuery({ queryKey: EMAIL_QUERY_KEY, queryFn: getEmailSettings, enabled: isServerAdmin });
  const emailProblem = emailHasProblem(email);

  // Don't hide editor-only items until we know the role (avoids flicker)
  const isEditorOrAbove =
    isPending || user?.role === "admin" || user?.role === "editor";

  // An address typed or kept: a section a demo server doesn't answer isn't opened there, nor before we know. Matched
  // as the routes match it (a "/" at the end, capitals).
  const { pathname } = useLocation();
  const unanswered = NAV_ITEMS.some((item) => item.notInDemo && matchPath(item.to, pathname));

  return (
    <div className="mx-auto max-w-4xl px-6 py-6">
      <h1 className="text-2xl font-semibold text-gray-100">Settings</h1>
      <div className="mt-6 flex flex-col gap-8 sm:flex-row">
        <nav className="flex shrink-0 flex-row flex-wrap gap-1 sm:w-48 sm:flex-col sm:flex-nowrap">
          {NAV_ITEMS.map((item) => {
            if (item.requireEditor && !isEditorOrAbove) return null;
            if (item.requireServerAdmin && !isPending && !isServerAdmin) return null;
            if (item.requireAdmin && !isPending && user?.role !== "admin") return null;
            if (item.notInDemo && (isPending || demo)) return null;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isActive }) =>
                  `rounded-lg px-3 py-2 text-sm font-medium transition-colors duration-150 ${
                    isActive
                      ? "bg-indigo-600/30 text-indigo-200"
                      : "text-gray-400 hover:bg-gray-800/80 hover:text-gray-200"
                  }`
                }
              >
                {item.label}
                {item.to === "/settings/ai" && aiProblem && (
                  <span
                    role="img"
                    aria-label="Vision AI is paused"
                    className="ml-2 inline-block h-2 w-2 rounded-full bg-red-500 align-middle"
                  />
                )}
                {item.to === "/settings/email" && emailProblem && (
                  <span
                    role="img"
                    aria-label="Email needs a look"
                    className="ml-2 inline-block h-2 w-2 rounded-full bg-red-500 align-middle"
                  />
                )}
                {item.to === "/settings/backups" && backupsProblem && (
                  <span
                    role="img"
                    aria-label="Backups need a look"
                    className="ml-2 inline-block h-2 w-2 rounded-full bg-red-500 align-middle"
                  />
                )}
                {item.to === "/settings/storage" && storageProblem && (
                  <span
                    role="img"
                    aria-label="Storage needs a look"
                    className="ml-2 inline-block h-2 w-2 rounded-full bg-red-500 align-middle"
                  />
                )}
              </NavLink>
            );
          })}
        </nav>
        <div className="min-w-0 flex-1">
          {unanswered && demo ? <Navigate to="/settings/account" replace /> : unanswered && isPending ? null : <Outlet />}
        </div>
      </div>
    </div>
  );
}
