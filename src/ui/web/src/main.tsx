import { StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { ErrorBoundary } from "./components/ErrorBoundary";
import BrowsePage from "./pages/BrowsePage";
import AllPhotosPage from "./pages/AllPhotosPage";
import NamedLinkPage from "./pages/NamedLinkPage";
import PublicProjectPage from "./pages/PublicProjectPage";
import LoginPage from "./pages/LoginPage";
import { getApiKey, onSignIn } from "./api/client";
import RequireAuth, { FollowOtherTabs } from "./components/RequireAuth";
import VisitorFrame from "./components/VisitorFrame";
import { page } from "./lib/loadPage";
import "./index.css";

// What a shared link opens, the grid and signing in are in the app's first file. Everything else has a file of its own,
// so that a visitor doesn't get the settings and admin pages too (main.files.test.ts keeps it so).
const AppShell = page(() => import("./components/AppShell"));
const AdminPage = page(() => import("./pages/AdminPage"));
const AdminUsersPage = page(() => import("./pages/AdminUsersPage"));
const AdminLogsPage = page(() => import("./pages/AdminLogsPage"));
const AdminAccountsPage = page(() => import("./pages/AdminAccountsPage"));
const ProjectsPage = page(() => import("./pages/ProjectsPage"));
const ProjectDetailPage = page(() => import("./pages/ProjectDetailPage"));
const ForgotPasswordPage = page(() => import("./pages/ForgotPasswordPage"));
const LibrariesPage = page(() => import("./pages/LibrariesPage"));
const LibrarySettingsPage = page(() => import("./pages/LibrarySettingsPage"));
const ResetPasswordPage = page(() => import("./pages/ResetPasswordPage"));
const JoinPage = page(() => import("./pages/JoinPage"));
const SetupPage = page(() => import("./pages/SetupPage"));
const WelcomePage = page(() => import("./pages/WelcomePage"));
const DismissedPeoplePage = page(() => import("./pages/DismissedPeoplePage"));
const PeopleChangesPage = page(() => import("./pages/PeopleChangesPage"));
const PeoplePage = page(() => import("./pages/PeoplePage"));
const PersonDetailPage = page(() => import("./pages/PersonDetailPage"));
const SettingsPage = page(() => import("./pages/SettingsPage"));
const ArchivePage = page(() => import("./pages/ArchivePage"));
const TrashPage = page(() => import("./pages/TrashPage"));
const AccountSection = page(() => import("./pages/settings/AccountSection"));
const PreferencesSection = page(() => import("./pages/settings/PreferencesSection"));
const PlaybackSection = page(() => import("./pages/settings/PlaybackSection"));
const AiSection = page(() => import("./pages/settings/AiSection"));
const ProcessingSection = page(() => import("./pages/settings/ProcessingSection"));
const FilesSection = page(() => import("./pages/settings/FilesSection"));
const NetworkSection = page(() => import("./pages/settings/NetworkSection"));
const BackupsSection = page(() => import("./pages/settings/BackupsSection"));
const StorageSection = page(() => import("./pages/settings/StorageSection"));
const SecuritySection = page(() => import("./pages/settings/SecuritySection"));
const ApiKeysSection = page(() => import("./pages/settings/ApiKeysSection"));
const DevicesSection = page(() => import("./pages/settings/DevicesSection"));
const LinksSection = page(() => import("./pages/settings/LinksSection"));
const PluginsSection = page(() => import("./pages/settings/PluginsSection"));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 30_000,
    },
  },
});

// A sign-in starts afresh: nothing kept from a public page or another person's session. (A page that needs signing
// in also follows other tabs: RequireAuth.)
onSignIn(() => queryClient.clear());

/** Pre-rename URLs (/collections, /public/collections) — keep old links working. */
function LegacyProjectRedirect({ base }: { base: string }) {
  const { projectId } = useParams();
  const location = useLocation();
  return <Navigate to={`${base}${projectId ? `/${projectId}` : ""}${location.search}`} replace />;
}

/** Around the app's pages: the sidebar and all. Someone signed out has only a public library's page, and none of that. */
function Frame() {
  return getApiKey() ? <AppShell /> : <VisitorFrame />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary wholeScreen>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <Suspense>
            <Routes>
              <Route path="/public/projects/:projectId" element={<FollowOtherTabs><PublicProjectPage /></FollowOtherTabs>} />
              <Route
                path="/public/collections/:projectId"
                element={<LegacyProjectRedirect base="/public/projects" />}
              />
              <Route path="/media/:name" element={<FollowOtherTabs><NamedLinkPage /></FollowOtherTabs>} />
              <Route path="/login" element={<LoginPage />} />
              <Route path="/setup" element={<SetupPage />} />
              <Route path="/forgot-password" element={<ForgotPasswordPage />} />
              <Route path="/reset-password" element={<ResetPasswordPage />} />
              <Route path="/join" element={<JoinPage />} />
              <Route path="/" element={<Frame />}>
                <Route path="libraries/:libraryId/browse" element={<FollowOtherTabs><BrowsePage /></FollowOtherTabs>} />
                <Route
                  index
                  element={<RequireAuth>{<LibrariesPage />}</RequireAuth>}
                />
                <Route
                  path="libraries/:libraryId/settings"
                  element={
                    <RequireAuth>
                      {<LibrarySettingsPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="browse"
                  element={
                    <RequireAuth>
                      {<AllPhotosPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="favorites"
                  element={<Navigate to="/browse?f=favorite:yes" replace />}
                />
                <Route
                  path="projects"
                  element={
                    <RequireAuth>
                      {<ProjectsPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="projects/:projectId"
                  element={
                    <RequireAuth>
                      {<ProjectDetailPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="archive"
                  element={
                    <RequireAuth>
                      {<ArchivePage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="trash"
                  element={
                    <RequireAuth>
                      {<TrashPage />}
                    </RequireAuth>
                  }
                />
                <Route path="collections" element={<LegacyProjectRedirect base="/projects" />} />
                <Route
                  path="collections/:projectId"
                  element={<LegacyProjectRedirect base="/projects" />}
                />
                <Route
                  path="people"
                  element={
                    <RequireAuth>
                      {<PeoplePage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="people/dismissed"
                  element={
                    <RequireAuth>
                      {<DismissedPeoplePage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="people/changes"
                  element={
                    <RequireAuth>
                      {<PeopleChangesPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="people/:personId"
                  element={
                    <RequireAuth>
                      {<PersonDetailPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="admin"
                  element={
                    <RequireAuth>
                      {<AdminPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="welcome"
                  element={
                    <RequireAuth>
                      {<WelcomePage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="admin/users"
                  element={
                    <RequireAuth>
                      {<AdminUsersPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="admin/accounts"
                  element={
                    <RequireAuth>
                      {<AdminAccountsPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="admin/logs"
                  element={
                    <RequireAuth>
                      {<AdminLogsPage />}
                    </RequireAuth>
                  }
                />
                <Route
                  path="settings"
                  element={
                    <RequireAuth>
                      {<SettingsPage />}
                    </RequireAuth>
                  }
                >
                  <Route index element={<Navigate to="/settings/account" replace />} />
                  <Route path="account" element={<AccountSection />} />
                  <Route path="preferences" element={<PreferencesSection />} />
                  <Route path="playback" element={<PlaybackSection />} />
                  <Route path="ai" element={<AiSection />} />
                  <Route path="processing" element={<ProcessingSection />} />
                  <Route path="files" element={<FilesSection />} />
                  <Route path="links" element={<LinksSection />} />
                  <Route path="network" element={<NetworkSection />} />
                  <Route path="backups" element={<BackupsSection />} />
                  <Route path="storage" element={<StorageSection />} />
                  <Route path="security" element={<SecuritySection />} />
                  <Route path="keys" element={<ApiKeysSection />} />
                  <Route path="devices" element={<DevicesSection />} />
                  <Route path="plugins" element={<PluginsSection />} />
                </Route>
              </Route>
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Suspense>
        </BrowserRouter>
      </QueryClientProvider>
    </ErrorBoundary>
  </StrictMode>,
);
