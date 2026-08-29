from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Job, Project, User
from backend.app.routers.ai import list_jobs


ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text("utf-8")


def test_job_list_filters_active_kinds_before_serializing_history(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'performance.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    admin = User(id="u_perf", username="perf", name="性能测试", password_hash="test", role="admin", active=1)
    db.add_all([
        admin,
        Project(id="p_perf", owner_id=admin.id, name="性能测试项目"),
        Job(id="j_active_video", project_id="p_perf", kind="render_video", status="running"),
        Job(id="j_active_image", project_id="p_perf", kind="render_storyboard", status="polling"),
        Job(id="j_unknown_video", project_id="p_perf", kind="render_video", status="unknown"),
        Job(id="j_history_video", project_id="p_perf", kind="render_video", status="success"),
    ])
    db.commit()

    rows = list_jobs(
        project_id="p_perf",
        limit=200,
        active_only=True,
        kinds="render_video",
        db=db,
        user=admin,
    )

    assert [row.id for row in rows] == ["j_active_video"]


def test_frontend_uses_server_side_active_filter_and_one_canvas_status_poll():
    sidebar = read("frontend/src/components/layout/Sidebar.tsx")
    client = read("frontend/src/api/client.ts")
    canvas = read("frontend/src/pages/StoryboardCanvasPage.tsx")

    assert "active_only?: boolean" in client
    assert "kinds?: string" in client
    assert "active_only: true" in sidebar
    assert canvas.count("useProjectTaskStatus(pid,") == 1


def test_production_assets_and_generated_media_have_explicit_cache_policy():
    main = read("backend/app/main.py")
    assets = read("backend/app/routers/assets.py")

    assert 'path.startswith("/assets/")' in main
    assert '"public, max-age=31536000, immutable"' in main
    assert '"private, max-age=31536000, immutable"' in assets
    assert '"private, max-age=60, must-revalidate"' in assets


def test_project_only_agent_drawer_is_not_in_the_home_entry_chunk():
    layout = read("frontend/src/components/layout/MainLayout.tsx")

    assert 'lazy(() => import("../agent/AgentDrawer"))' in layout
    assert "<Suspense fallback={null}>" in layout
