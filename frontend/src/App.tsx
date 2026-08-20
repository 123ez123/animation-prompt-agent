import { Routes, Route } from "react-router-dom";
import MainLayout from "./components/layout/MainLayout";
import ErrorBoundary from "./components/ErrorBoundary";
import ProjectListPage from "./pages/ProjectListPage";
import NewProjectPage from "./pages/NewProjectPage";
import ScriptAnalysisPage from "./pages/ScriptAnalysisPage";
import DirectorStatementPage from "./pages/DirectorStatementPage";
import AssetManagementPage from "./pages/AssetManagementPage";
import ArtDirectionPage from "./pages/ArtDirectionPage";
import PromptGenerationPage from "./pages/PromptGenerationPage";
import StoryboardCanvasPage from "./pages/StoryboardCanvasPage";
import MusicGenerationPage from "./pages/MusicGenerationPage";
import SkillEditorPage from "./pages/SkillEditorPage";
import DirectingSkillLibraryPage from "./pages/DirectingSkillLibraryPage";
import AuthGate from "./components/auth/AuthGate";
import UserManagementPage from "./pages/UserManagementPage";
import AdminSystemPage from "./pages/AdminSystemPage";
import SettingsPage from "./pages/SettingsPage";

export default function App() {
  return (
    <ErrorBoundary><AuthGate>
      <Routes>
        <Route element={<MainLayout />}>
          <Route path="/" element={<ProjectListPage />} />
          <Route path="/projects/new" element={<NewProjectPage />} />
          <Route path="/projects/:pid/analyze" element={<ScriptAnalysisPage />} />
          <Route path="/projects/:pid/director" element={<DirectorStatementPage />} />
          <Route path="/projects/:pid/assets" element={<AssetManagementPage />} />
          <Route path="/projects/:pid/art-direction" element={<ArtDirectionPage />} />
          <Route path="/projects/:pid/prompts" element={<PromptGenerationPage />} />
          <Route path="/projects/:pid/storyboard" element={<StoryboardCanvasPage />} />
          <Route path="/projects/:pid/music" element={<MusicGenerationPage />} />
          <Route path="/skill-editor" element={<SkillEditorPage />} />
          <Route path="/directing-skills" element={<DirectingSkillLibraryPage />} />
          <Route path="/users" element={<UserManagementPage />} />
          <Route path="/admin/system" element={<AdminSystemPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </AuthGate></ErrorBoundary>
  );
}
