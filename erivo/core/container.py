import os
import socket
from collections.abc import AsyncIterator
from uuid import uuid4

import httpx
from dishka import AsyncContainer, Provider, Scope, from_context, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider
from fastapi import Request
from redis.asyncio import Redis

from erivo.api.errors import DomainError
from erivo.api.live import LiveService
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.service import AlertService
from erivo.domains.dashboard.service import DashboardService
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.events.service import EventService
from erivo.domains.events.storage import FileStorage, LocalStorage, S3Storage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.service import IdentityService
from erivo.domains.ingest.auth import ProjectKeyCache
from erivo.domains.ingest.buffer import EventBuffer, ValkeyStreamBuffer
from erivo.domains.ingest.controller import IngestController
from erivo.domains.ingest.limits import RateLimiter
from erivo.domains.ingest.service import IngestService
from erivo.domains.issues.service import IssueService
from erivo.domains.organizations.service import OrganizationService
from erivo.domains.outcomes.service import OutcomeService
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.service import ProjectKeyLoader, ProjectService
from erivo.domains.projects.vcs import VcsService
from erivo.domains.releases.native import NativeSymbolicationService
from erivo.domains.releases.service import ReleaseService
from erivo.domains.telemetry.service import TelemetryService
from erivo.domains.telemetry.uptime import UptimeService


class AppProvider(Provider):
    scope = Scope.APP

    settings = from_context(provides=Settings)

    @provide
    async def database(self, settings: Settings) -> AsyncIterator[Database]:
        database = Database(settings)
        if settings.lite:
            await database.create_schema()
        await database.require_duckdb()
        yield database
        await database.dispose()

    @provide
    async def redis(self, settings: Settings) -> AsyncIterator[Redis]:
        redis = create_valkey(settings.VALKEY_URL)
        yield redis
        await redis.aclose()

    @provide
    def storage(self, settings: Settings) -> FileStorage:
        if settings.FILE_STORAGE == "local":
            return LocalStorage(settings.FILE_STORAGE_PATH)
        return S3Storage(settings)

    @provide
    async def buffer(self, redis: Redis, settings: Settings) -> AsyncIterator[EventBuffer]:
        consumer = f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex}"
        buffer = ValkeyStreamBuffer(
            redis,
            consumer,
            settings.INGEST_BUFFER_HIGH_WATERMARK,
        )
        await buffer.initialize()
        yield buffer

    project_key_loader = provide(ProjectKeyLoader)

    @provide
    def key_cache(self, loader: ProjectKeyLoader) -> ProjectKeyCache:
        return ProjectKeyCache(loader)

    rate_limiter = provide(RateLimiter)
    identity = provide(IdentityService)
    organizations = provide(OrganizationService)
    vcs = provide(VcsService)
    projects = provide(ProjectService)
    issues = provide(IssueService)
    dashboard = provide(DashboardService)
    events = provide(EventService)
    outcomes = provide(OutcomeService)
    telemetry = provide(TelemetryService)
    uptime = provide(UptimeService)
    native_symbolication = provide(NativeSymbolicationService)
    symbolicator = provide(Symbolicator)
    pipeline = provide(IngestPipelineService)
    releases = provide(ReleaseService)

    @provide
    async def http_client(self) -> AsyncIterator[httpx.AsyncClient]:
        client = httpx.AsyncClient(timeout=10, follow_redirects=False)
        yield client
        await client.aclose()

    @provide
    def secrets(self, settings: Settings) -> SecretBox:
        return SecretBox(settings.SECRET_KEY)

    alerts = provide(AlertService)
    partitions = provide(PartitionManager)
    live = provide(LiveService)

    @provide
    def ingest(
        self,
        key_cache: ProjectKeyCache,
        rate_limiter: RateLimiter,
        buffer: EventBuffer,
        outcomes: OutcomeService,
    ) -> IngestService:
        return IngestService(key_cache, rate_limiter, buffer, outcomes)

    ingest_controller = provide(IngestController)


class RequestProvider(Provider):
    scope = Scope.REQUEST

    @provide
    async def current_user(
        self,
        request: Request,
        identity: IdentityService,
    ) -> AuthenticatedUser:
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            raise DomainError(401, "unauthorized", "Bearer token required")
        return await identity.authenticate(header[7:].strip())


def create_container(settings: Settings) -> AsyncContainer:
    return make_async_container(
        AppProvider(),
        RequestProvider(),
        FastapiProvider(),
        context={Settings: settings},
    )
