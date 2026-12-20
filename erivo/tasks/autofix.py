"""One supervised scheduler in beat or the single Lite process."""

import asyncio
import logging

from erivo.adapters.autofix.kubernetes import ContainerProfile, KubernetesConfig
from erivo.core.settings import Settings
from erivo.domains.autofix.clusters import AutoFixClusters
from erivo.domains.autofix.service import AutoFixService

logger = logging.getLogger(__name__)


def runtime_config(settings: Settings) -> KubernetesConfig:
    if len(settings.SECRET_KEY.strip()) < 32:
        raise ValueError("AutoFix requires a private SECRET_KEY of at least 32 characters")
    if not settings.AUTOFIX_GITHUB_APP_ID or not settings.AUTOFIX_GITHUB_PRIVATE_KEY:
        raise ValueError("Configure the AutoFix GitHub App before enabling scheduling")
    return KubernetesConfig(
        namespace=settings.AUTOFIX_NAMESPACE,
        gateway_url=settings.AUTOFIX_GATEWAY_URL,
        profiles={
            k: ContainerProfile.model_validate(v) for k, v in settings.AUTOFIX_PROFILES.items()
        },
        api_url=settings.AUTOFIX_KUBE_API,
        token_file=settings.AUTOFIX_TOKEN_FILE,
        runtime_class=settings.AUTOFIX_RUNTIME_CLASS,
    )


async def schedule_autofix(
    service: AutoFixService, settings: Settings, stop: asyncio.Event, clusters: AutoFixClusters
) -> None:
    config = runtime_config(settings)
    interval = settings.AUTOFIX_INTERVAL_MINUTES * 60
    loop = asyncio.get_running_loop()
    while not stop.is_set():
        next_tick = loop.time() + interval
        try:
            await service.batch(lambda project_id: clusters.backend(project_id, config))
        except Exception as exc:
            logger.error("autofix_batch_failed type=%s", type(exc).__name__)
        try:
            async with asyncio.timeout(max(1, next_tick - loop.time())):
                await stop.wait()
        except TimeoutError:
            pass
