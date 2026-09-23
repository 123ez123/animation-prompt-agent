from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text("utf-8")


def test_global_job_tracking_is_scoped_to_project() -> None:
    store = read("frontend/src/store/jobStore.ts")
    assert "activeById: Record<string, JobState>" in store
    assert "_timers: Record<string, ReturnType<typeof setInterval>>" in store
    assert "getJob: (projectId: string | undefined, kind: string) => JobState | null" in store
    assert "updateJob: (jobId: string, state: Partial<JobState>) => void" in store
    assert "const JOB_STORAGE_KEY = \"animation_prompt_agent_active_jobs\"" in store
    assert "startTracking: (jobId: string, kind: string, projectId: string)" in store

    for path, kind in (
        ("frontend/src/pages/ScriptAnalysisPage.tsx", "analyze"),
        ("frontend/src/pages/PromptGenerationPage.tsx", "generate_prompts"),
        ("frontend/src/components/agent/AgentDrawer.tsx", "generate_director_statements"),
    ):
        page = read(path)
        assert f'getJob(pid, "{kind}")' in page
        assert "useJobStore((s) => s.active)" not in page


def test_expired_session_returns_frontend_to_login_gate() -> None:
    client = read("frontend/src/api/client.ts")
    gate = read("frontend/src/components/auth/AuthGate.tsx")
    assert 'status === 401' in client
    assert 'dispatchEvent(new CustomEvent("auth-session-expired"))' in client
    assert 'addEventListener("auth-session-expired", expireSession)' in gate


def test_director_autosave_does_not_clear_edits_made_in_flight() -> None:
    page = read("frontend/src/pages/DirectorStatementPage.tsx")
    assert "editRevisionRef.current !== revisionAtStart" in page
    assert "saveInFlightRef.current" in page
    assert "segDirectorMapRef.current" in page


def test_director_page_opens_the_assistant_for_segment_statements_only() -> None:
    page = read("frontend/src/pages/DirectorStatementPage.tsx")
    drawer = read("frontend/src/components/agent/AgentDrawer.tsx")
    store = read("frontend/src/store/projectStore.ts")

    assert "AI 帮我写分段阐述" in page
    assert "确认总阐述并打开导演助手" in page
    assert "AI 初稿 · 待确认" in page
    assert "confirmDirectorOverview" in page
    assert "openDirectingAssistant" in page
    assert "await confirmDirectorOverview(pid)" in page
    assert "await load();\n      openDirectingAssistant();" in page
    assert "directorTaskStatus.isRunning" in page
    assert "director-primary-action" in page
    assert "directingAssistantRequest" in store
    assert 'setActiveMode("directing")' in drawer
    assert "不会修改整集导演总阐述" in drawer


def test_sidebar_uses_complete_durable_job_states_and_adaptive_polling() -> None:
    sidebar = read("frontend/src/components/layout/Sidebar.tsx")
    lifecycle = read("frontend/src/utils/jobLifecycle.ts")
    assert 'import { ACTIVE_JOB_STATUSES } from "../../utils/jobLifecycle"' in sidebar
    for status in ("submitting", "accepted", "polling", "downloading", "persisting", "cancel_requested"):
        assert f'"{status}"' in lifecycle
    assert "return list?.length ? 2500 : 15000" in sidebar
    assert "ACTIVE_JOB_STATUSES.has(job.status)" in sidebar
    assert "const active = ACTIVE_JOB_STATUSES.has(job.status)" in sidebar


def test_task_center_keeps_timestamp_on_one_line_and_moves_actions_below_content() -> None:
    sidebar = read("frontend/src/components/layout/Sidebar.tsx")
    styles = read("frontend/src/styles/global.css")
    assert 'className="task-center-time"' in sidebar
    assert 'className="task-center-actions"' in sidebar
    assert 'width="min(560px, 96vw)"' in sidebar
    assert 'actions={' not in sidebar
    assert ".studio-drawer .task-center-time" in styles
    assert "white-space: nowrap" in styles
    assert ".studio-drawer .task-center-actions" in styles


def test_workspace_layouts_wrap_long_text_and_reflow_on_narrow_screens() -> None:
    styles = read("frontend/src/styles/global.css")
    continuous = read("frontend/src/pages/ContinuousStoryboardPage.tsx")
    assets = read("frontend/src/pages/AssetManagementPage.tsx")
    director = read("frontend/src/pages/DirectorStatementPage.tsx")
    new_project = read("frontend/src/pages/NewProjectPage.tsx")
    canvas = read("frontend/src/pages/StoryboardCanvasPage.tsx")
    admin = read("frontend/src/pages/AdminSystemPage.tsx")
    users = read("frontend/src/pages/UserManagementPage.tsx")

    assert 'className="continuous-storyboard-workspace"' in continuous
    assert 'className="asset-editor-layout"' in assets
    assert 'className="director-segment-grid"' in director
    assert 'className="new-project-basics-grid"' in new_project
    assert ".workspace-page .ant-card-head-title" in styles
    assert "overflow-wrap: anywhere" in styles
    assert "@media (max-width: 1200px)" in styles
    assert ".continuous-storyboard-aside" in styles
    assert ".asset-editor-layout" in styles
    assert ".settings-tabs.ant-tabs-left" in styles
    assert 'width: "min(440px, calc(100vw - 24px))"' in canvas
    assert 'scroll={{ x: 620 }}' in admin
    assert 'scroll={{ x: 620 }}' in users


def test_project_folder_filters_scroll_instead_of_crushing_labels() -> None:
    styles = read("frontend/src/styles/global.css")
    sidebar = read("frontend/src/components/layout/Sidebar.tsx")

    folder_rule = styles.split(".project-folder-item {", 1)[1].split("}", 1)[0]
    assert "flex: 0 0 auto" in folder_rule
    assert "width: auto" in folder_rule
    assert 'aria-label="收起侧栏"' in sidebar
    assert 'aria-label="用户管理"' in sidebar
    assert 'aria-label="系统管理"' in sidebar
    assert 'aria-label="退出登录"' in sidebar


def test_phase_one_workspace_polish_preserves_readability_and_action_hierarchy() -> None:
    styles = read("frontend/src/styles/global.css")
    header = read("frontend/src/components/layout/PageHeader.tsx")
    continuous = read("frontend/src/pages/ContinuousStoryboardPage.tsx")
    music = read("frontend/src/pages/MusicGenerationPage.tsx")
    art = read("frontend/src/pages/ArtDirectionPage.tsx")

    assert "--text-muted: #8b95a3" in styles
    assert '<Typography.Title level={1}>{title}</Typography.Title>' in header
    assert ".page-header-left {\n    flex-basis: auto;" in styles
    assert "grid-template-columns: 240px minmax(0, 1fr)" in styles
    assert 'className="production-sequence-actions"' in continuous
    assert 'type={planConfirmed && promptsReady ? "primary" : "default"}' in continuous
    assert 'disabled={!planConfirmed || !state?.groups.length || !promptsReady || !!job || !!state?.source_stale}' in continuous
    assert 'aria-label="选择连续分镜剧情段"' in continuous
    assert 'className="compact-success-alert"' in music
    assert 'className="compact-success-alert"' in art
    assert 'className="art-direction-skill-select"' in art
