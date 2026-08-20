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
