import { Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { AddRepositoryPage } from "./pages/AddRepositoryPage";
import { ErrorPage, RequireAuth } from "./pages/ErrorPage";
import { GuidePage } from "./pages/GuidePage";
import { IndexingProgressPage } from "./pages/IndexingProgressPage";
import { InspectorPage } from "./pages/InspectorPage";
import { LandingPage } from "./pages/LandingPage";
import { RepositoriesPage } from "./pages/RepositoriesPage";
import { SettingsPage } from "./pages/SettingsPage";
import { WorkspacePage } from "./pages/WorkspacePage";

export function AppRoutes() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route
          path="/repos"
          element={
            <RequireAuth>
              <RepositoriesPage />
            </RequireAuth>
          }
        />
        <Route
          path="/repos/new"
          element={
            <RequireAuth>
              <AddRepositoryPage />
            </RequireAuth>
          }
        />
        <Route
          path="/repos/:id/indexing"
          element={
            <RequireAuth>
              <IndexingProgressPage />
            </RequireAuth>
          }
        />
        <Route
          path="/repos/:id"
          element={
            <RequireAuth>
              <WorkspacePage />
            </RequireAuth>
          }
        />
        <Route
          path="/repos/:id/guide"
          element={
            <RequireAuth>
              <GuidePage />
            </RequireAuth>
          }
        />
        <Route
          path="/repos/:id/inspector"
          element={
            <RequireAuth>
              <InspectorPage />
            </RequireAuth>
          }
        />
        <Route
          path="/repos/:id/settings"
          element={
            <RequireAuth>
              <SettingsPage />
            </RequireAuth>
          }
        />
        <Route path="/sample" element={<WorkspacePage isSample />} />
        <Route path="/sample/guide" element={<GuidePage isSample />} />
        <Route path="/sample/inspector" element={<InspectorPage isSample />} />
        <Route path="/sample/settings" element={<SettingsPage isSample />} />
        <Route path="*" element={<ErrorPage kind="not_found" />} />
      </Routes>
    </Layout>
  );
}
