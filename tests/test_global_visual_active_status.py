from __future__ import annotations

import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Job
from backend.app.routers.global_visual_direction import _active_card_job


def test_card_job_stays_active_after_provider_accepts_it(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'visual-job.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add(Job(
            id="job_visual_accepted",
            project_id="p_visual",
            kind="global_visual_direction_image",
            status="accepted",
            result=json.dumps({"card_id": "master"}),
        ))
        db.commit()
        assert _active_card_job(db, "p_visual", "global_visual_direction_image", "master") is not None
