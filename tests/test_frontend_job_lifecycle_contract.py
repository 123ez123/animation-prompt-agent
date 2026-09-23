from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text("utf-8")


def test_frontend_has_one_durable_job_state_contract() -> None:
    lifecycle = read("frontend/src/utils/jobLifecycle.ts")
    assert "export const ACTIVE_JOB_STATUSES" in lifecycle
    assert "export const TERMINAL_JOB_STATUSES" in lifecycle
    for status in (
        "created", "submitting", "accepted", "polling", "provider_succeeded",
        "downloading", "persisting", "pending", "running", "reconciling",
        "cancel_requested", "recovering",
    ):
        assert f'"{status}"' in lifecycle
    for status in ("success", "failed", "canceled", "unknown", "resubmit_allowed"):
        assert f'"{status}"' in lifecycle


def test_every_long_running_frontend_poller_stops_on_review_states() -> None:
    for path in (
        "frontend/src/store/jobStore.ts",
        "frontend/src/pages/ArtDirectionPage.tsx",
        "frontend/src/pages/AssetManagementPage.tsx",
        "frontend/src/pages/ContinuousStoryboardPage.tsx",
        "frontend/src/pages/GlobalVisualDirectionPage.tsx",
        "frontend/src/pages/MusicGenerationPage.tsx",
        "frontend/src/pages/StoryboardCanvasPage.tsx",
    ):
        source = read(path)
        assert "isJobTerminal" in source, f"{path} must use the shared terminal-state contract"


def test_restored_music_jobs_include_every_active_durable_phase() -> None:
    source = read("frontend/src/pages/MusicGenerationPage.tsx")
    assert "isJobActive(item.status)" in source
