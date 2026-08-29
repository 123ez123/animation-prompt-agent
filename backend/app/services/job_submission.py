"""Shared durable submission identity for paid background work."""
from __future__ import annotations

import hashlib
import functools
import inspect
import json
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from ..models import Job

ACTIVE_STATUSES = {"created", "submitting", "accepted", "polling", "provider_succeeded", "downloading", "persisting", "pending", "running", "unknown", "reconciling", "cancel_requested", "recovering"}
_TRANSPORT_ONLY_KEYS = {"client_request_id", "existing_task_id", "request_id", "retry_count"}


def _semantic_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _semantic_value(item) for key, item in value.items() if str(key) not in _TRANSPORT_ONLY_KEYS}
    if isinstance(value, (list, tuple)):
        return [_semantic_value(item) for item in value]
    if isinstance(value, str):
        return value.strip()
    return value


def request_fingerprint(target: dict[str, Any]) -> str:
    """Hash only semantically relevant, JSON-safe request data."""
    canonical = json.dumps(_semantic_value(target), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def find_active_duplicate(db: Session, project_id: str, kind: str, fingerprint: str, client_request_id: str = "") -> Job | None:
    if not fingerprint:
        return None
    if client_request_id:
        by_client = (
            db.query(Job)
            .filter(Job.project_id == project_id, Job.kind == kind, Job.client_request_id == client_request_id)
            .order_by(Job.created_at.desc(), Job.id.desc())
            .first()
        )
        # A stable client ID identifies one logical click/request forever. A
        # terminal receipt is still the authoritative replay result after a
        # lost HTTP response; deliberate retries must use a new client ID.
        if by_client:
            return by_client
    rows = (
        db.query(Job)
        .filter(Job.project_id == project_id, Job.kind == kind, Job.request_fingerprint == fingerprint)
        .order_by(Job.created_at.desc(), Job.id.desc())
        .all()
    )
    return next((job for job in rows if job.status in ACTIVE_STATUSES), None)


def find_active_target(db: Session, project_id: str, kind: str, target_key: str, target_id: str) -> Job | None:
    """Find paid work already owning a business target, regardless of parameters."""
    for job in db.query(Job).filter(Job.project_id == project_id, Job.kind == kind).order_by(Job.created_at.desc(), Job.id.desc()).all():
        if job.status not in ACTIVE_STATUSES:
            continue
        try:
            snapshot = json.loads(job.resume_data or "{}")
        except (TypeError, json.JSONDecodeError):
            snapshot = {}
        current: Any = snapshot
        for part in target_key.split("."):
            current = current.get(part) if isinstance(current, dict) else None
        if str(current or "") == str(target_id):
            return job
    return None


def find_recent_success(db: Session, project_id: str, kind: str, fingerprint: str, seconds: int = 60) -> Job | None:
    cutoff = datetime.now() - timedelta(seconds=max(1, seconds))
    rows = db.query(Job).filter(Job.project_id == project_id, Job.kind == kind, Job.request_fingerprint == fingerprint, Job.status == "success").order_by(Job.created_at.desc(), Job.id.desc()).limit(10).all()
    for job in rows:
        try:
            result = json.loads(job.result or "{}")
        except (TypeError, json.JSONDecodeError):
            result = {}
        try:
            completed = datetime.fromisoformat(str(result.get("completed_at") or job.created_at or ""))
        except (TypeError, ValueError):
            continue
        if completed >= cutoff:
            return job
    return None


def stamp_submission(job: Job, *, fingerprint: str, client_request_id: str = "", provider: str = "", resume_data: dict[str, Any] | None = None) -> None:
    job.client_request_id = client_request_id or f"srv_{secrets.token_hex(10)}"
    job.request_fingerprint = fingerprint
    job.provider = provider
    if resume_data is not None:
        job.resume_data = json.dumps(resume_data, ensure_ascii=False)


def mark_unknown(job: Job, message: str) -> None:
    try:
        result = json.loads(job.result or "{}")
    except (TypeError, json.JSONDecodeError):
        result = {}
    result.update({"stage": "unknown", "message": message})
    job.status = "unknown"
    job.error = ""
    job.result = json.dumps(result, ensure_ascii=False)
    job.reconciled_at = datetime.now().isoformat(timespec="seconds")


def durable_sync_receipt(kind: str, *, seconds: int = 60):
    """Persist and replay a short-lived receipt for synchronous paid calls.

    The decorated route must expose a SQLAlchemy ``db`` argument and a project
    ``pid`` argument. Path parameters plus the JSON body form the semantic
    fingerprint. This closes double-click, HTTP replay and multi-tab windows
    without pretending a synchronous provider has a queryable task ID.
    """
    def decorate(func):
        signature = inspect.signature(func)

        @functools.wraps(func)
        async def wrapped(*args, **kwargs):
            bound = signature.bind_partial(*args, **kwargs)
            db: Session = bound.arguments["db"]
            pid = str(bound.arguments.get("pid") or "")
            def serializable(value: Any) -> Any:
                if hasattr(value, "model_dump"):
                    return value.model_dump()
                return value
            payload = {
                key: serializable(value) for key, value in bound.arguments.items()
                if key not in {"db", "user"} and isinstance(serializable(value), (str, int, float, bool, list, dict, type(None)))
            }
            fingerprint = request_fingerprint({"kind": kind, **payload})
            recent = find_recent_success(db, pid, kind, fingerprint, seconds)
            if recent:
                try:
                    cached = json.loads(recent.result or "{}").get("response")
                    if cached is not None:
                        return cached
                except (TypeError, json.JSONDecodeError):
                    pass
            body = bound.arguments.get("body")
            client_id = str(body.get("client_request_id") or "") if isinstance(body, dict) else ""
            duplicate = find_active_duplicate(db, pid, kind, fingerprint, client_id)
            if duplicate:
                from fastapi import HTTPException
                if duplicate.status == "success":
                    try:
                        cached = json.loads(duplicate.result or "{}").get("response")
                    except (TypeError, json.JSONDecodeError):
                        cached = None
                    if cached is not None:
                        return cached
                if duplicate.status not in ACTIVE_STATUSES:
                    raise HTTPException(409, f"该请求编号已有{duplicate.status}任务记录；如需重新执行，请发起新的操作")
                raise HTTPException(409, "相同付费请求正在处理中，请勿重复提交")
            receipt = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind=kind, status="running")
            stamp_submission(receipt, fingerprint=fingerprint, client_request_id=client_id, provider="llm", resume_data=payload)
            db.add(receipt)
            db.commit()
            try:
                response = await func(*args, **kwargs)
                current = db.query(Job).filter_by(id=receipt.id).first()
                if current:
                    current.status = "success"
                    current.result = json.dumps({"response": serializable(response), "completed_at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, default=str)
                    db.commit()
                return response
            except Exception as exc:
                db.rollback()
                current = db.query(Job).filter_by(id=receipt.id).first()
                if current:
                    current.status = "failed"
                    current.error = str(exc)[:500]
                    db.commit()
                raise

        return wrapped
    return decorate
