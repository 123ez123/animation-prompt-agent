"""SQLite 数据库初始化，WAL 模式。"""
from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

engine = create_engine(
    settings.db_url,
    connect_args={"check_same_thread": False},
    pool_size=10,
    max_overflow=20,
    pool_timeout=30,
)

@event.listens_for(engine, "connect")
def _set_wal(dbapi_connection, _connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def ensure_schema_migrations() -> None:
    """补齐轻量字段迁移。

    项目目前没有 Alembic 迁移系统，所以这里用非常保守的 SQLite ALTER TABLE。
    只添加缺失字段，不改已有数据，避免影响现有项目。
    """
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_documents_project_kind ON documents(project_id, kind)"
        )
        project_columns = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(projects)").fetchall()
        }
        if "deleted_at" not in project_columns:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN deleted_at VARCHAR DEFAULT ''")
        if "folder_id" not in project_columns:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN folder_id VARCHAR DEFAULT ''")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_projects_folder_id ON projects(folder_id)")
        if "owner_id" not in project_columns:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN owner_id VARCHAR DEFAULT ''")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_projects_owner_id ON projects(owner_id)")

        job_columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(jobs)").fetchall()}
        if "resume_data" not in job_columns:
            conn.exec_driver_sql("ALTER TABLE jobs ADD COLUMN resume_data TEXT DEFAULT ''")
        for name, definition in {
            "client_request_id": "VARCHAR DEFAULT ''",
            "request_fingerprint": "VARCHAR DEFAULT ''",
            "provider": "VARCHAR DEFAULT ''",
            "reconcile_attempts": "INTEGER DEFAULT 0",
            "reconciled_at": "VARCHAR DEFAULT ''",
        }.items():
            if name not in job_columns:
                conn.exec_driver_sql(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_jobs_submission_identity ON jobs(project_id, kind, request_fingerprint)")
        # A client request ID represents one logical user action for its
        # project and job kind, including after success or failure. Older
        # versions allowed sequential duplicates; retain the earliest receipt
        # and clear only the duplicate transport IDs before enforcing it.
        duplicate_client_ids = conn.exec_driver_sql(
            """
            SELECT project_id, kind, client_request_id, MIN(rowid) AS keep_rowid
            FROM jobs
            WHERE client_request_id <> ''
            GROUP BY project_id, kind, client_request_id
            HAVING COUNT(*) > 1
            """
        ).fetchall()
        for project_id, kind, client_request_id, keep_rowid in duplicate_client_ids:
            conn.exec_driver_sql(
                """
                UPDATE jobs SET client_request_id = ''
                WHERE project_id = ? AND kind = ? AND client_request_id = ? AND rowid <> ?
                """,
                (project_id, kind, client_request_id, keep_rowid),
            )
        conn.exec_driver_sql(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS ux_jobs_client_request
            ON jobs(project_id, kind, client_request_id)
            WHERE client_request_id <> ''
            """
        )
        # 最后一层付费保护：应用层的“先查再插”在多 Worker 并发下存在竞态窗口。
        # 部分唯一索引只锁住活动/待对账任务；成功、失败或明确放行后仍可重新生成。
        conn.exec_driver_sql(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS ux_jobs_active_submission
            ON jobs(project_id, kind, request_fingerprint)
            WHERE request_fingerprint <> '' AND status IN (
                'created','submitting','accepted','polling','provider_succeeded','downloading',
                'persisting','pending','running','unknown','reconciling','cancel_requested','recovering'
            )
            """
        )

        # 文件夹是首页项目管理用的轻量结构；独立成表，才能保留空文件夹。
        conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS project_folders (
                id VARCHAR PRIMARY KEY,
                name VARCHAR NOT NULL,
                created_at VARCHAR
            )
            """
        )
        folder_columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(project_folders)").fetchall()}
        if "owner_id" not in folder_columns:
            conn.exec_driver_sql("ALTER TABLE project_folders ADD COLUMN owner_id VARCHAR DEFAULT ''")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_project_folders_owner_id ON project_folders(owner_id)")

        log_columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(operation_logs)").fetchall()}
        if "actor_id" not in log_columns:
            conn.exec_driver_sql("ALTER TABLE operation_logs ADD COLUMN actor_id VARCHAR")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_operation_logs_actor_id ON operation_logs(actor_id)")
        if "actor_name" not in log_columns:
            conn.exec_driver_sql("ALTER TABLE operation_logs ADD COLUMN actor_name VARCHAR DEFAULT '系统'")


def get_db() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
