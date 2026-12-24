import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import AppShell from "./components/AppShell";
import { ErrorBoundary } from "./components/ErrorBoundary";
import AdminPage from "./pages/AdminPage";
import AdminUsersPage from "./pages/AdminUsersPage";
import AdminLogsPage from "./pages/AdminLogsPage";
import AdminAccountsPage from "./pages/AdminAccountsPage";
import BrowsePage from "./pages/BrowsePage";
import ProjectsPage from "./pages/ProjectsPage";
import UnifiedBrowsePage from "./pages/UnifiedBrowsePage";
import ProjectDetailPage from "./pages/ProjectDetailPage";
import PublicProjectPage from "./pages/PublicProjectPage";
import ForgotPasswordPage from "./pages/ForgotPasswordPage";
import LibrariesPage from "./pages/LibrariesPage";
import LibrarySettingsPage from "./pages/LibrarySettingsPage";
import LoginPage from "./pages/LoginPage";
import ResetPasswordPage from "./pages/ResetPasswordPage";
import JoinPage from "./pages/JoinPage";
import SetupPage from "./pages/SetupPage";
import WelcomePage from "./pages/WelcomePage";
import DismissedPeoplePage from "./pages/DismissedPeoplePage";
import PeopleChangesPage from "./pages/PeopleChangesPage";
import PeoplePage from "./pages/PeoplePage";
import PersonDetailPage from "./pages/PersonDetailPage";
import SettingsPage from "./pages/SettingsPage";
import ArchivePage from "./pages/ArchivePage";
import TrashPage from "./pages/TrashPage";
import AccountSection from "./pages/settings/AccountSection";
import PreferencesSection from "./pages/settings/PreferencesSection";
import PlaybackSection from "./pages/settings/PlaybackSection";
import AiSection from "./pages/settings/AiSection";
import ProcessingSection from "./pages/settings/ProcessingSection";
import FilesSection from "./pages/settings/FilesSection";
import NetworkSection from "./pages/settings/NetworkSection";
import BackupsSection from "./pages/settings/BackupsSection";
import StorageSection from "./pages/settings/StorageSection";
import SecuritySection from "./pages/settings/SecuritySection";
import ApiKeysSection from "./pages/settings/ApiKeysSection";
import DevicesSection from "./pages/settings/DevicesSection";
import PluginsSection from "./pages/settings/PluginsSection";
import { onSignIn } from "./api/client";
import PasswordWindow from "./components/PasswordWindow";
import RequireAuth, { FollowOtherTabs } from "./components/RequireAuth";
import "./index.css";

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

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary wholeScreen>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <Routes>
            <Route path="/public/projects/:projectId" element={<FollowOtherTabs><PublicProjectPage /></FollowOtherTabs>} />
            <Route
              path="/public/collections/:projectId"
              element={<LegacyProjectRedirect base="/public/projects" />}
            />
            <Route path="/login" element={<LoginPage />} />
            <Route path="/setup" element={<SetupPage />} />
            <Route path="/forgot-password" element={<ForgotPasswordPage />} />
            <Route path="/reset-password" element={<ResetPasswordPage />} />
            <Route path="/join" element={<JoinPage />} />
            <Route path="/" element={<AppShell />}>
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
                    {<UnifiedBrowsePage />}
                  </RequireAuth>
                }
              />
              <Route
                path="favorites"
                element={<Navigate to="/browse?favorite=true" replace />}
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
          <PasswordWindow />
        </BrowserRouter>
      </QueryClientProvider>
    </ErrorBoundary>
  </StrictMode>,
);
