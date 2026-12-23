import asyncio
import logging
from typing import TYPE_CHECKING, Any

from dishka import AsyncContainer
from sqlalchemy.engine import make_url

from erivo.core.settings import Settings
from erivo.domains.alerts.service import AlertService
from erivo.domains.cron.service import CronService
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.investigation.service import InvestigationService
from erivo.domains.issues.service import IssueService
from erivo.domains.outcomes.service import OutcomeService
from erivo.domains.performance.service import PerformanceService
from erivo.domains.telemetry.uptime import UptimeService

if TYPE_CHECKING:
    from procrastinate import App

logger = logging.getLogger(__name__)


async def create_jobs(
    container: AsyncContainer,
    periodic: bool,
) -> tuple[Any, Any]:
    from procrastinate import App, PsycopgConnector, RetryStrategy

    settings = await container.get(Settings)
    conninfo = (
        make_url(settings.DATABASE_URL)
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )
    app = App(
        connector=PsycopgConnector(
            conninfo=conninfo,
            min_size=1,
            max_size=3,
        )
    )

    @app.task(
        name="alerts.deliver",
        queue="notifications",
        retry=RetryStrategy(max_attempts=5, exponential_wait=2),
    )
    async def deliver_task(delivery_id: int) -> None:
        service = await container.get(AlertService)
        await service.deliver(delivery_id)

    @app.task(name="maintenance.partitions", queue="maintenance")
    async def partitions(timestamp: int = 0) -> None:
        manager = await container.get(PartitionManager)
        await manager.maintain()

    @app.task(name="maintenance.retention", queue="maintenance")
    async def retention(timestamp: int = 0) -> None:
        manager = await container.get(PartitionManager)
        await manager.cleanup()

    @app.task(name="issues.user_counts", queue="maintenance")
    async def user_counts(timestamp: int = 0) -> None:
        service = await container.get(IssueService)
        await service.refresh_user_counts()

    @app.task(name="alerts.frequency", queue="maintenance")
    async def frequency(timestamp: int = 0) -> None:
        service = await container.get(AlertService)
        await service.check_frequency()

    @app.task(name="alerts.metrics", queue="maintenance")
    async def metrics(timestamp: int = 0) -> None:
        service = await container.get(AlertService)
        await service.check_metrics()

    _register_monitors(app, container, periodic)

    if periodic:
        app.periodic(cron="0 * * * *")(partitions)
        app.periodic(cron="*/5 * * * *")(retention)
        app.periodic(cron="* * * * *")(user_counts)
        app.periodic(cron="* * * * *")(frequency)
        app.periodic(cron="* * * * *")(metrics)

    return app, deliver_task


def _register_monitors(app: "App", container: AsyncContainer, periodic: bool) -> None:
    @app.task(name="monitors.check", queue="maintenance")
    async def monitors(timestamp: int = 0) -> None:
        service = await container.get(UptimeService)
        await service.check_due()

    @app.task(name="investigation.check", queue="maintenance")
    async def check_investigation(timestamp: int = 0) -> None:
        service = await container.get(InvestigationService)
        await service.check_due()

    @app.task(name="cron.check", queue="maintenance")
    async def check_cron(timestamp: int = 0) -> None:
        service = await container.get(CronService)
        await service.check_due()

    @app.task(name="performance.check", queue="maintenance")
    async def check_performance(timestamp: int = 0) -> None:
        service = await container.get(PerformanceService)
        await service.check_due()

    if periodic:
        app.periodic(cron="*/5 * * * *")(check_performance)
        app.periodic(cron="* * * * *")(check_cron)
        app.periodic(cron="*/2 * * * *")(check_investigation)
        app.periodic(cron="* * * * *")(monitors)


async def outbox_loop(
    container: AsyncContainer,
    task: Any,
    stop: asyncio.Event,
) -> None:
    alerts = await container.get(AlertService)
    outcomes = await container.get(OutcomeService)
    while not stop.is_set():
        try:
            await alerts.dispatch_outbox(task)
            await outcomes.drain()
        except Exception:
            logger.exception("outbox_cycle_failed")
        try:
            async with asyncio.timeout(5):
                await stop.wait()
        except TimeoutError:
            pass
