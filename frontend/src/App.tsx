import { lazy, Suspense } from "react";
import { Routes, Route } from "react-router-dom";
import MainLayout from "./components/layout/MainLayout";
import ErrorBoundary from "./components/ErrorBoundary";
import AuthGate from "./components/auth/AuthGate";

const ProjectListPage = lazy(() => import("./pages/ProjectListPage"));
const NewProjectPage = lazy(() => import("./pages/NewProjectPage"));
const ScriptAnalysisPage = lazy(() => import("./pages/ScriptAnalysisPage"));
const DirectorStatementPage = lazy(() => import("./pages/DirectorStatementPage"));
const GlobalVisualDirectionPage = lazy(() => import("./pages/GlobalVisualDirectionPage"));
const AssetManagementPage = lazy(() => import("./pages/AssetManagementPage"));
const ArtDirectionPage = lazy(() => import("./pages/ArtDirectionPage"));
const PromptGenerationPage = lazy(() => import("./pages/PromptGenerationPage"));
const ContinuousStoryboardPage = lazy(() => import("./pages/ContinuousStoryboardPage"));
const StoryboardCanvasPage = lazy(() => import("./pages/StoryboardCanvasPage"));
const MusicGenerationPage = lazy(() => import("./pages/MusicGenerationPage"));
const VideoBlueprintPage = lazy(() => import("./pages/VideoBlueprintPage"));
const SkillEditorPage = lazy(() => import("./pages/SkillEditorPage"));
const DirectingSkillLibraryPage = lazy(() => import("./pages/DirectingSkillLibraryPage"));
const UserManagementPage = lazy(() => import("./pages/UserManagementPage"));
const AdminSystemPage = lazy(() => import("./pages/AdminSystemPage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));

export default function App() {
  return (
    <ErrorBoundary><AuthGate>
      <Suspense fallback={<div style={{ padding: 32, textAlign: "center" }}>页面加载中…</div>}>
        <Routes>
          <Route element={<MainLayout />}>
            <Route path="/" element={<ProjectListPage />} />
            <Route path="/projects/new" element={<NewProjectPage />} />
            <Route path="/projects/:pid/analyze" element={<ScriptAnalysisPage />} />
            <Route path="/projects/:pid/director" element={<DirectorStatementPage />} />
            <Route path="/projects/:pid/global-visual-direction" element={<GlobalVisualDirectionPage />} />
            <Route path="/projects/:pid/assets" element={<AssetManagementPage />} />
            <Route path="/projects/:pid/art-direction" element={<ArtDirectionPage />} />
            <Route path="/projects/:pid/prompts" element={<PromptGenerationPage />} />
            <Route path="/projects/:pid/continuous-storyboard" element={<ContinuousStoryboardPage />} />
            <Route path="/projects/:pid/storyboard" element={<StoryboardCanvasPage />} />
            <Route path="/projects/:pid/music" element={<MusicGenerationPage />} />
            <Route path="/projects/:pid/video-blueprint" element={<VideoBlueprintPage />} />
            <Route path="/skill-editor" element={<SkillEditorPage />} />
            <Route path="/directing-skills" element={<DirectingSkillLibraryPage />} />
            <Route path="/users" element={<UserManagementPage />} />
            <Route path="/admin/system" element={<AdminSystemPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Route>
        </Routes>
      </Suspense>
    </AuthGate></ErrorBoundary>
  );
}
