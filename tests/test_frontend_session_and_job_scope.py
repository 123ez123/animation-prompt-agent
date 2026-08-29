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
