"""One supervised scheduler in beat or the single Lite process."""

import asyncio
import logging

from erivo.core.settings import Settings
from erivo.domains.autofix.clusters import AutoFixClusters
from erivo.domains.autofix.service import AutoFixService
from erivo.domains.autofix.settings import runtime_config

logger = logging.getLogger(__name__)


async def schedule_autofix(
    service: AutoFixService, settings: Settings, stop: asyncio.Event, clusters: AutoFixClusters
) -> None:
    interval = settings.AUTOFIX_INTERVAL_MINUTES * 60
    loop = asyncio.get_running_loop()
    while not stop.is_set():
        next_tick = loop.time() + interval
        try:
            await service.batch(
                lambda project_id: clusters.backend(project_id, runtime_config(settings))
            )
        except Exception as exc:
            logger.error("autofix_batch_failed type=%s", type(exc).__name__)
        try:
            async with asyncio.timeout(max(1, next_tick - loop.time())):
                await stop.wait()
        except TimeoutError:
            pass
