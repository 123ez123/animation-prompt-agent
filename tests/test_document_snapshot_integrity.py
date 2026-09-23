import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Project
from backend.app.routers.storyboard import save_storyboard
from backend.app.services import document_backups


def test_conditional_storyboard_save_keeps_the_previous_document_snapshot(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'snapshot.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    project_id = "p_snapshot"
    old_canvas = {"nodes": [{"id": "old", "data": {"prompt": "不可丢失的旧版本"}}], "edges": []}
    db.add(Project(id=project_id, owner_id="", name="画布快照测试"))
    db.add(Document(project_id=project_id, kind="storyboard", data=json.dumps(old_canvas, ensure_ascii=False), version=1))
    db.commit()
    backup_root = tmp_path / "project-data"
    monkeypatch.setattr(document_backups, "project_data_dir", lambda _pid: backup_root)
    document_backups.register_document_backup_events()

    save_storyboard(
        project_id,
        {"nodes": [{"id": "new", "data": {"prompt": "新版本"}}], "edges": []},
        silent=True,
        expected_version=1,
        db=db,
    )

    snapshots = list((backup_root / "backups" / "storyboard").glob("*.json"))
    assert len(snapshots) == 1
    assert json.loads(snapshots[0].read_text("utf-8")) == old_canvas
