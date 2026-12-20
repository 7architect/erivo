"""Advance durable runs without holding a transaction across network calls."""

import asyncio
import hashlib
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, suppress
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import orjson
from pydantic import SecretStr

from erivo.api.errors import DomainError
from erivo.core.crypto import ENCRYPTED_PREFIX, SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.autofix.evidence_repository import EvidenceRepository
from erivo.domains.autofix.gateway import Result, capability
from erivo.domains.autofix.github import GitHubApp, GitHubError, Snapshot, validate_changes
from erivo.domains.autofix.models import AutoFixRun
from erivo.domains.autofix.queue import AutoFixQueue
from erivo.domains.autofix.runtime import (
    ExecutionBackend,
    ExecutionError,
    ExecutionRef,
    ExecutionSpec,
)
from erivo.domains.autofix.settings import AutoFixSettingsService, RuntimeConfig

type BackendFactory = Callable[[int], AbstractAsyncContextManager[ExecutionBackend]]
type Phase = Literal["agent", "checks"]
POLL_SECONDS = 3
PHASE_TIMEOUT = timedelta(minutes=10)


class _LeaseLostError(Exception):
    """A revoked or superseded worker must not clear a new owner's state."""


class _CancelledError(Exception):
    pass


class AutoFixService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        configs: AutoFixSettingsService,
        queue: AutoFixQueue,
        box: SecretBox,
        github: GitHubApp,
    ) -> None:
        self._evidence = EvidenceRepository(database)
        self._settings = settings
        self._configs = configs
        self._queue = queue
        self._box = box
        self._github = github

    async def batch(self, backend_for: BackendFactory) -> None:
        remaining = self._settings.AUTOFIX_BATCH_LIMIT
        while remaining > 0:
            # Claim only work we can start immediately. Waiting for another wave can
            # exceed the lease duration.
            runs = await self._queue.claim(min(remaining, self._settings.AUTOFIX_CONCURRENCY))
            if not runs:
                break
            remaining -= len(runs)
            async with asyncio.TaskGroup() as group:
                for run in runs:
                    group.create_task(self._project_run(run, backend_for))

    async def _project_run(self, run: AutoFixRun, backend_for: BackendFactory) -> None:
        try:
            async with backend_for(run.project_id) as backend:
                await self.process(run, backend)
        except ExecutionError as exc:
            await self._queue.finish(run, "failed", reason=exc.reason, retryable=exc.retryable)

    async def process(self, run: AutoFixRun, backend: ExecutionBackend) -> None:
        # Cancellation of the scheduler leaves the checkpoint and Job intact for reclaim.
        try:
            await self._advance(run, backend)
            return
        except _LeaseLostError:
            pass
        except _CancelledError as exc:
            await self._queue.finish(run, "cancelled", reason=str(exc))
        except (ExecutionError, GitHubError) as exc:
            await self._queue.finish(run, "failed", reason=exc.reason, retryable=exc.retryable)
        except DomainError as exc:
            await self._queue.finish(run, "failed", reason=exc.code)
        except TimeoutError:
            await self._queue.finish(run, "failed", reason="network_timeout", retryable=True)
        except (KeyError, ValueError, TypeError):
            await self._queue.finish(run, "failed", reason="invalid_execution_state")
        # Revoke the capability before deleting a failed or cancelled Job.
        if run.state.get("ref") and not run.state.get("completed"):
            # finish() may have lost its lease to another owner of this same Job.
            current = await self._queue.current(run.id)
            if current and current.status == "running":
                return
            with suppress(ExecutionError, ValueError):
                await backend.cancel(ExecutionRef.model_validate(run.state["ref"]))

    async def _authorize(self, run: AutoFixRun) -> RuntimeConfig:
        if not await self._queue.renew(run):
            raise _LeaseLostError
        config = await self._configs.runtime(run.project_id)
        if not config or config.version != run.config_version:
            raise _CancelledError("configuration_changed")
        if run.state.get("phase") == "checks" and config.mode != "draft_pr":
            raise _CancelledError("configuration_changed")
        return config

    async def _checkpoint(self, run: AutoFixRun, state: dict[str, Any]) -> None:
        if not await self._queue.checkpoint(run, state):
            raise _LeaseLostError
        run.state = state

    async def _start(self, run: AutoFixRun, phase: Phase, task: dict[str, Any]) -> None:
        execution_id = str(uuid4())
        raw = orjson.dumps({**task, "execution_id": execution_id})
        state = {
            "execution_id": execution_id,
            "phase": phase,
            "deadline": (datetime.now(UTC) + PHASE_TIMEOUT).isoformat(),
            "base_sha": task["base_sha"],
            "input": self._box.encrypt(raw.decode()),
        }
        await self._checkpoint(run, state)

    async def _advance(self, run: AutoFixRun, backend: ExecutionBackend) -> None:
        config = await self._authorize(run)
        if not run.state:
            evidence = await self._evidence.load(run)
            async with asyncio.timeout(75):
                snapshot = await self._github.snapshot(
                    evidence.project, evidence.release, evidence.paths
                )
            task = {
                **asdict(snapshot),
                "context": evidence.context,
                "mode": config.mode,
                "provider": config.provider,
                "model": config.model,
            }
            await self._start(run, "agent", task)
        if run.state["phase"] == "agent":
            task, result = await self._execute(run, backend)
            if not result.changes:
                await self._queue.finish(run, "succeeded", summary=result.summary)
                return
            if config.mode != "draft_pr":
                raise _CancelledError("configuration_changed")
            await asyncio.to_thread(validate_changes, _snapshot(task), result.changes)
            await self._start(
                run, "checks", {**task, "changes": result.changes, "summary": result.summary}
            )
        if run.state["phase"] != "checks":
            raise ExecutionError("invalid_phase")
        task, result = await self._execute(run, backend)
        if not result.verified or result.changes:
            await self._queue.finish(
                run,
                "failed",
                reason="checks_failed",
                summary=f"{task['summary']}\n{result.summary}"[:4000],
            )
            return
        evidence = await self._evidence.load(run)
        await self._authorize(run)
        async with asyncio.timeout(75):
            url = await self._github.publish(
                evidence.project, _snapshot(task), task["changes"], run.id, run.issue_id
            )
        await self._queue.finish(run, "succeeded", summary=task["summary"], pr_url=url)

    async def _execute(
        self, run: AutoFixRun, backend: ExecutionBackend
    ) -> tuple[dict[str, Any], Result]:
        config = await self._authorize(run)
        state = run.state
        raw = self._decrypt(state["input"])
        task: dict[str, Any] = orjson.loads(raw)
        if (
            task["execution_id"] != state["execution_id"]
            or task["base_sha"] != state["base_sha"]
            or task["mode"] != config.mode
            or (task["repo"], task["branch"]) != (config.repository, config.branch)
        ):
            raise ExecutionError("invalid_execution_state")
        if not state.get("completed"):
            await self._observe(run, backend, config, raw)
        current = await self._queue.current(run.id)
        if not current or current.lease_token != run.lease_token:
            raise _LeaseLostError
        if current.state.get("execution_id") != state["execution_id"]:
            raise _LeaseLostError
        if "result" not in current.state:
            raise ExecutionError("missing_result")
        result = Result.model_validate_json(self._decrypt(current.state["result"]["data"]))
        if (
            result.execution_id != state["execution_id"]
            or result.base_sha != state["base_sha"]
            or (result.verified and state["phase"] != "checks")
        ):
            raise ExecutionError("invalid_result")
        # Only a completed Job AND its matching artifact permit the next phase.
        # Persist completion before deletion so recovery never has to infer success from 404.
        await self._checkpoint(run, {**current.state, "completed": True})
        if "ref" in run.state:
            with suppress(ExecutionError):
                await backend.cleanup(ExecutionRef.model_validate(run.state["ref"]))
        return task, result

    def _decrypt(self, encrypted: str) -> str:
        if not encrypted.startswith(ENCRYPTED_PREFIX):
            raise ExecutionError("invalid_artifact")
        return self._box.decrypt(encrypted)

    async def _observe(
        self, run: AutoFixRun, backend: ExecutionBackend, config: RuntimeConfig, raw: str
    ) -> None:
        state = run.state
        execution_id = state["execution_id"]
        spec = ExecutionSpec(
            execution_id=UUID(execution_id),
            run_id=run.id,
            attempt=run.attempt,
            phase=state["phase"],
            profile=config.profile,
            deadline=datetime.fromisoformat(state["deadline"]),
            token=SecretStr(capability(self._settings, run.id, execution_id)),
            input_sha256=hashlib.sha256(raw.encode()).hexdigest(),
        )
        ref = ExecutionRef.model_validate(state["ref"]) if "ref" in state else None
        while datetime.now(UTC) < spec.deadline:
            await self._authorize(run)
            try:
                if ref is None:
                    ref = await backend.ensure(spec)
                    run.state = {**state, "ref": ref.model_dump(mode="json")}
                    await self._checkpoint(run, run.state)
                status = await backend.inspect(ref)
            except ExecutionError as exc:
                # A transient API outage must not cause a second execution to start.
                if not exc.retryable:
                    raise
            else:
                if status.state == "succeeded":
                    return
                if status.state == "cancelled":
                    raise _CancelledError("job_cancelled")
                if status.state in ("failed", "missing"):
                    raise ExecutionError(status.reason or status.state, retryable=status.retryable)
            await asyncio.sleep(POLL_SECONDS)
        raise ExecutionError("deadline_exceeded")


def _snapshot(task: dict[str, Any]) -> Snapshot:
    return Snapshot(
        repo=task["repo"],
        branch=task["branch"],
        base_sha=task["base_sha"],
        release_sha=task["release_sha"],
        files=task["files"],
        release_files=task["release_files"],
    )
