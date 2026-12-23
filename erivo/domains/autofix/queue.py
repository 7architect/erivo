from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from erivo.core.db import Database
from erivo.domains.autofix.models import AutoFixRun
from erivo.domains.autofix.repository import AutoFixRepository

LEASE = timedelta(seconds=120)
MAX_ATTEMPTS = 3


class AutoFixQueue:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def current(self, run_id: int) -> AutoFixRun | None:
        async with self._database.session() as session:
            return await AutoFixRepository(session).current(run_id)

    async def claim(self, limit: int = 5) -> list[AutoFixRun]:
        if limit < 1:
            return []
        async with self._database.transaction() as session:
            now = datetime.now(UTC)
            runs = await AutoFixRepository(session).due(now, limit)
            for run in runs:
                # Reclaiming an expired lease resumes the same Job and attempt.
                if run.status == "queued":
                    run.attempt += 1
                run.status = "running"
                run.reason = None
                run.due_at = now + LEASE
                run.lease_token = uuid4()
            return runs

    async def renew(self, run: AutoFixRun) -> bool:
        async with self._database.transaction() as session:
            now = datetime.now(UTC)
            row = await AutoFixRepository(session).locked(run.id, now)
            if row is None or row.lease_token != run.lease_token:
                return False
            row.due_at = now + LEASE
            return True

    async def checkpoint(self, run: AutoFixRun, state: dict[str, Any]) -> bool:
        async with self._database.transaction() as session:
            row = await AutoFixRepository(session).locked(run.id, datetime.now(UTC))
            if row is None or row.lease_token != run.lease_token:
                return False
            # Only the gateway writes these fields. Never lose a concurrent submission.
            updated = {k: v for k, v in state.items() if k not in ("result", "calls")}
            if row.state.get("execution_id") == state.get("execution_id"):
                for key in ("result", "calls"):
                    if key in row.state:
                        updated[key] = row.state[key]
            row.state = updated
            return True

    async def reserve_call(self, run_id: int, execution_id: str, limit: int) -> bool:
        async with self._database.transaction() as session:
            row = await AutoFixRepository(session).locked(run_id, datetime.now(UTC))
            if row is None or row.state.get("execution_id") != execution_id:
                return False
            calls = int(row.state.get("calls", 0))
            if "result" in row.state or calls >= limit:
                return False
            row.state = {**row.state, "calls": calls + 1}
            return True

    async def result(self, run_id: int, execution_id: str, payload: dict[str, Any]) -> bool:
        async with self._database.transaction() as session:
            row = await AutoFixRepository(session).locked(run_id, datetime.now(UTC))
            if row is None or row.state.get("execution_id") != execution_id:
                return False
            if "result" in row.state:
                return False
            row.state = {**row.state, "result": payload}
            return True

    async def finish(
        self,
        run: AutoFixRun,
        status: str,
        *,
        reason: str | None = None,
        summary: str | None = None,
        pr_url: str | None = None,
        patch: str | None = None,
        retryable: bool = False,
    ) -> bool:
        if status not in ("succeeded", "failed", "cancelled"):
            raise ValueError("invalid final status")
        async with self._database.transaction() as session:
            now = datetime.now(UTC)
            row = await AutoFixRepository(session).locked(run.id, now)
            if row is None or row.lease_token != run.lease_token:
                return False
            row.lease_token = None
            row.reason = reason
            if status == "failed" and retryable and row.attempt < MAX_ATTEMPTS:
                if row.state.get("phase") != "publish":
                    row.state = {}
                row.status = "queued"
                row.due_at = now + timedelta(minutes=2 ** (row.attempt - 1))
            else:
                phase = row.state.get("phase")
                row.state = row.state.get("history", {})
                if phase == "checks" and status == "failed":
                    row.state["check_status"] = "failed"
                elif pr_url and row.state.get("verification") == "ci":
                    row.state["check_status"] = "pending_ci"
                if patch:
                    row.state = {**row.state, "patch": patch}
                row.status = status
                row.summary = summary
                row.pr_url = pr_url
                row.due_at = None
                row.finished_at = now
            return True
