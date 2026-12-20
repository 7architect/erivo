import asyncio
import logging
from collections.abc import AsyncGenerator, Coroutine
from contextlib import asynccontextmanager
from typing import Any

from dishka import AsyncContainer
from redis.asyncio import Redis

from erivo.api.live import LiveService
from erivo.core.db import Database
from erivo.core.health import report_health
from erivo.core.settings import Settings
from erivo.domains.alerts.service import AlertService
from erivo.domains.autofix.clusters import AutoFixClusters
from erivo.domains.autofix.service import AutoFixService
from erivo.domains.cron.service import CronService
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.ingest.buffer import EventBuffer
from erivo.domains.investigation.service import InvestigationService
from erivo.domains.issues.service import IssueService
from erivo.domains.outcomes.service import OutcomeService
from erivo.domains.performance.service import PerformanceService
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.telemetry.uptime import UptimeService
from erivo.tasks.autofix import runtime_config, schedule_autofix
from erivo.tasks.jobs import create_jobs, outbox_loop

logger = logging.getLogger(__name__)


class TaskSupervisor:
    def __init__(self) -> None:
        self._tasks: list[asyncio.Task[None]] = []

    def start(self, coroutine: Coroutine[Any, Any, None], name: str) -> None:
        self._tasks.append(asyncio.create_task(coroutine, name=name))

    def monitor(self, database: Database, redis: Redis) -> None:
        self.start(report_health(tuple(self._tasks), database, redis), "heartbeat")

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        results = await asyncio.gather(*self._tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception) and not isinstance(
                result,
                asyncio.CancelledError,
            ):
                logger.error(
                    "background_task_failed",
                    exc_info=(type(result), result, result.__traceback__),
                )


async def lite_maintenance(
    alerts: AlertService,
    uptime: UptimeService,
    performance: PerformanceService,
    cron: CronService,
    investigation: InvestigationService,
    outcomes: OutcomeService,
    issues: IssueService,
    partitions: PartitionManager,
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        try:
            await outcomes.drain()
            await alerts.dispatch_outbox()
            await alerts.check_frequency()
            await alerts.check_metrics()
            await uptime.check_due()
            await performance.check_due()
            await cron.check_due()
            await investigation.check_due()
            await issues.refresh_user_counts()
            await partitions.cleanup()
        except Exception:
            logger.exception("lite_maintenance_failed")
        try:
            async with asyncio.timeout(10):
                await stop.wait()
        except TimeoutError:
            pass


async def _start_autofix(
    container: AsyncContainer, settings: Settings, supervisor: TaskSupervisor, stop: asyncio.Event
) -> None:
    role = settings.SERVER_ROLE
    lite = settings.lite
    if role in ("api", "all"):
        supervisor.start((await container.get(AutoFixClusters)).watch(stop), "autofix-smoke")
    if settings.AUTOFIX_GATEWAY_URL and (role in ("beat", "all") or (lite and role == "api")):
        runtime_config(settings)
        supervisor.start(
            schedule_autofix(
                await container.get(AutoFixService),
                settings,
                stop,
                await container.get(AutoFixClusters),
            ),
            "autofix",
        )


@asynccontextmanager
async def running(container: AsyncContainer) -> AsyncGenerator[AsyncContainer]:
    settings = await container.get(Settings)
    lite = settings.lite
    supervisor = TaskSupervisor()
    stop = asyncio.Event()
    jobs = None
    deliver_task = None
    outcomes: OutcomeService | None = None

    try:
        await container.get(EventBuffer)
        role = settings.SERVER_ROLE

        if role in ("api", "all"):
            outcomes = await container.get(OutcomeService)
            live = await container.get(LiveService)
            supervisor.start(live.run(stop), "pubsub")
            supervisor.start(outcomes.flush_loop(stop), "outcomes-flush")

        await _start_autofix(container, settings, supervisor, stop)

        if role in ("worker", "beat", "all") and not lite:
            jobs, deliver_task = await create_jobs(container, role in ("beat", "all"))
            await jobs.open_async()
            queues = {
                "worker": ["notifications"],
                "beat": ["maintenance"],
                "all": ["notifications", "maintenance"],
            }[role]
            supervisor.start(
                jobs.run_worker_async(
                    queues=queues,
                    concurrency=3,
                    install_signal_handlers=False,
                ),
                "procrastinate",
            )

        if role in ("worker", "all"):
            pipeline = await container.get(IngestPipelineService)
            outcomes = await container.get(OutcomeService)
            supervisor.start(pipeline.run(stop), "pipeline")
            if deliver_task is not None:
                supervisor.start(
                    outbox_loop(container, deliver_task, stop),
                    "outbox",
                )

        if lite and role in ("api", "all"):
            supervisor.start(
                lite_maintenance(
                    await container.get(AlertService),
                    await container.get(UptimeService),
                    await container.get(PerformanceService),
                    await container.get(CronService),
                    await container.get(InvestigationService),
                    outcomes or await container.get(OutcomeService),
                    await container.get(IssueService),
                    await container.get(PartitionManager),
                    stop,
                ),
                "lite-maintenance",
            )

        if role in ("worker", "beat"):
            supervisor.monitor(await container.get(Database), await container.get(Redis))

        yield container
    finally:
        stop.set()
        await supervisor.stop()
        if outcomes is not None:
            try:
                await outcomes.flush()
            except Exception:
                logger.exception("final_outcomes_flush_failed")
        if jobs is not None:
            await jobs.close_async()
        await container.close()
