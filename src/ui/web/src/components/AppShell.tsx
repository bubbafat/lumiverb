import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getApiKey, getCurrentUser } from "../api/client";
import { Sidebar } from "./Sidebar";
import { BottomNav } from "./BottomNav";
import { CommandPalette } from "./CommandPalette";
import { FramedPage } from "./FramedPage";
import { KeyboardShortcuts } from "./KeyboardShortcuts";
import PasswordWindow from "./PasswordWindow";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import { fetchPages } from "../lib/loadPage";
import { useShowsProjects } from "../lib/useShowsProjects";
import { useReports } from "../lib/useReports";
import { healthAlert, useSystemHealth } from "../lib/useSystemHealth";

const SIDEBAR_COLLAPSED_KEY = "lv_sidebar_collapsed";

export default function AppShell() {
  const [collapsed, setCollapsed] = useState(false);
  const [mainEl, setMainEl] = useState<HTMLElement | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);

  useEffect(() => {
    try {
      const stored = window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY);
      if (stored === "true") setCollapsed(true);
      if (stored === "false") setCollapsed(false);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => fetchPages(), []);

  // Global keyboard shortcuts
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      // ⌘K / Ctrl+K — library switcher
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
        return;
      }
      // ? — keyboard reference (not in an input, not when lightbox is open)
      if (e.key === "?") {
        const tag = document.activeElement?.tagName;
        const isInput =
          tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
        const lightboxOpen = Boolean(document.querySelector('[data-lightbox="true"]'));
        if (!isInput && !lightboxOpen) {
          setShortcutsOpen((o) => !o);
        }
      }
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, []);

  // Admin, and its dot (the system's health), for admins only. Hidden until the
  // role is known: never shown to someone it isn't for. Asked again until it's
  // known: a page opened while the server restarts (an upgrade) would otherwise
  // go on without the role, hiding every admin's control.
  const { data: me } = useQuery({
    queryKey: ["settings", "me"],
    queryFn: getCurrentUser,
    enabled: Boolean(getApiKey()),
    refetchInterval: (query) => (query.state.status === "error" ? 5_000 : false),
  });
  const isAdmin = me?.role === "admin";
  const showsProjects = useShowsProjects();
  const health = useSystemHealth(undefined, isAdmin);
  const adminAlert = isAdmin ? healthAlert(health.data, health.isError) : null;
  const reports = useReports(isAdmin).data?.items.length ?? 0;

  const sidebarWidth = collapsed ? "w-12" : "w-64";

  return (
    <div className="flex h-screen overflow-hidden bg-gray-950 text-gray-100">
      {/* Sidebar — hidden on a phone, upright or sideways (sideways: index.css), visible on md+ */}
      <div
        className={`hidden md:block sideways:hidden ${sidebarWidth} transition-all duration-200 motion-reduce:transition-none`}
      >
        <Sidebar
          collapsed={collapsed}
          onToggleCollapsed={() => setCollapsed((prev) => !prev)}
          onOpenPalette={() => setPaletteOpen(true)}
          adminAlert={adminAlert}
          reports={reports}
          showAdmin={isAdmin}
        />
      </div>
      <ScrollContainerContext.Provider value={mainEl}>
        <main
          ref={setMainEl}
          className="flex-1 overflow-auto pb-safe-offset-16 md:pb-0 sideways:pb-safe-offset-10"
        >
          {me?.demo && (
            <p role="status" className="border-b border-indigo-900/60 bg-indigo-950/60 px-4 py-2 text-center text-sm text-indigo-200">
              You're trying Lumiverb as a viewer: search, browse and open anything. Nothing here can be changed.
            </p>
          )}
          <FramedPage />
        </main>
      </ScrollContainerContext.Provider>
      <BottomNav adminAlert={adminAlert} reports={reports} showAdmin={isAdmin} showProjects={showsProjects} />

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      <KeyboardShortcuts
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
      />
      <PasswordWindow />
    </div>
  );
}
