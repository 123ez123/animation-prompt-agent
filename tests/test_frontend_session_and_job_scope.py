from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text("utf-8")


def test_global_job_tracking_is_scoped_to_project() -> None:
    store = read("frontend/src/store/jobStore.ts")
    assert "projectId: string | null" in store
    assert "startTracking: (jobId: string, kind: string, projectId: string)" in store

    for path in (
        "frontend/src/pages/ScriptAnalysisPage.tsx",
        "frontend/src/pages/PromptGenerationPage.tsx",
        "frontend/src/components/agent/AgentDrawer.tsx",
    ):
        assert "activeJob.projectId === pid" in read(path)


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
    assert "确认并开始写分段阐述" in page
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
