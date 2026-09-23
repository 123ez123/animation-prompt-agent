"""Deterministic provider double implementing the image-client task contract.

Used by recovery tests; production workers use the same `submit_task` /
`poll_task` / storage hand-off contract, so fault cases exercise the real
reconciliation boundary without network access or paid credentials.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any


class AcceptedButDisconnected(RuntimeError):
    def __init__(self, task_id: str):
        super().__init__("provider accepted task but response connection was lost")
        self.task_id = task_id


class MockTaskProvider:
    """A no-network task provider for the complete paid-task state matrix.

    A scenario may be a named fault or a list of provider payloads/exceptions.
    This deliberately models query-side ambiguity: workers must reconcile the
    same task ID and must never submit a replacement task as a side effect.
    """
    def __init__(self, scenarios: dict[str, str | list[Any]] | None = None):
        self.scenarios = scenarios or {}
        self.submits: list[tuple[str, dict]] = []
        self.queries: defaultdict[str, int] = defaultdict(int)

    async def submit_task(self, endpoint: str, payload: dict) -> str:
        task_id = f"mock-{len(self.submits) + 1}"
        self.submits.append((endpoint, payload))
        if self.scenarios.get(task_id) == "accepted_disconnect":
            raise AcceptedButDisconnected(task_id)
        return task_id

    async def poll_task(self, task_id: str, **_kwargs) -> dict:
        self.queries[task_id] += 1
        scenario = self.scenarios.get(task_id, "success")
        attempt = self.queries[task_id]
        if isinstance(scenario, list):
            outcome = scenario[min(attempt - 1, len(scenario) - 1)] if scenario else "success"
            if isinstance(outcome, Exception):
                raise outcome
            if isinstance(outcome, dict):
                return outcome
            scenario = str(outcome)
        if scenario == "query_once_fails" and attempt == 1:
            raise RuntimeError("temporary query failure")
        if scenario == "rate_limit_once" and attempt == 1:
            raise RuntimeError("429 rate limited")
        if scenario == "server_error_once" and attempt == 1:
            raise RuntimeError("503 provider unavailable")
        if scenario in {"pending", "delayed", "pending_then_success"} and attempt == 1:
            return {"status": "RUNNING"}
        if scenario == "forever_processing":
            return {"status": "RUNNING"}
        if scenario in {"failed", "provider_failed"}:
            return {"status": "FAILED", "errorMessage": "mock permanent failure"}
        if scenario in {"empty", "success_empty"}:
            return {"status": "SUCCESS", "results": []}
        if scenario == "malformed":
            return {"status": "SUCCESS", "results": [{"not_url": True}]}
        if scenario == "download_failed":
            return {"status": "SUCCESS", "results": [{"url": "https://mock.invalid/download-fails.png"}]}
        if scenario == "expired_url":
            return {"status": "SUCCESS", "results": [{"url": "https://mock.invalid/expired.png"}]}
        if scenario == "empty_file":
            return {"status": "SUCCESS", "results": [{"url": "mock://empty-file"}]}
        if scenario == "corrupt_image":
            return {"status": "SUCCESS", "results": [{"url": "mock://corrupt-image"}]}
        if scenario == "duplicate_result":
            return {"status": "SUCCESS", "results": [{"url": "https://mock.invalid/result.png"}, {"url": "https://mock.invalid/result.png"}]}
        if scenario == "batch_partial":
            return {"status": "SUCCESS", "results": [{"url": "https://mock.invalid/ok.png"}], "failed": [{"id": "item-2", "error": "mock failure"}]}
        return {"status": "SUCCESS", "results": [{"url": "https://mock.invalid/result.png"}]}
