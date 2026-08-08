import { Routes, Route } from "react-router-dom";
import MainLayout from "./components/layout/MainLayout";
import ProjectListPage from "./pages/ProjectListPage";
import NewProjectPage from "./pages/NewProjectPage";
import ScriptAnalysisPage from "./pages/ScriptAnalysisPage";
import AssetManagementPage from "./pages/AssetManagementPage";
import PromptGenerationPage from "./pages/PromptGenerationPage";
import StoryboardCanvasPage from "./pages/StoryboardCanvasPage";
import SkillEditorPage from "./pages/SkillEditorPage";

export default function App() {
  return (
    <Routes>
      <Route element={<MainLayout />}>
        <Route path="/" element={<ProjectListPage />} />
        <Route path="/projects/new" element={<NewProjectPage />} />
        <Route path="/projects/:pid/analyze" element={<ScriptAnalysisPage />} />
        <Route path="/projects/:pid/assets" element={<AssetManagementPage />} />
        <Route path="/projects/:pid/prompts" element={<PromptGenerationPage />} />
        <Route path="/projects/:pid/storyboard" element={<StoryboardCanvasPage />} />
        <Route path="/skill-editor" element={<SkillEditorPage />} />
      </Route>
    </Routes>
  );
}
