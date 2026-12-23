import hmac
import zlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

from dishka import AsyncContainer
from dishka.integrations.fastapi import DishkaRoute, setup_dishka
from fastapi import APIRouter, FastAPI, Request
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.asyncio import Redis
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import (
    JSONResponse,
    PlainTextResponse,
    Response,
)
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

from erivo.api.errors import DomainError, install_errors
from erivo.api.live import router as live_router
from erivo.core.container import create_container
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.alerts.controller import router as alerts
from erivo.domains.audit.controller import router as audit
from erivo.domains.autofix.cluster_controller import router as autofix_cluster
from erivo.domains.autofix.controller import router as autofix
from erivo.domains.autofix.gateway_controller import router as autofix_gateway
from erivo.domains.cron.controller import router as cron
from erivo.domains.dashboard.controller import router as dashboard
from erivo.domains.discover.controller import router as discover
from erivo.domains.events.controller import router as events
from erivo.domains.fingerprints.controller import router as fingerprints
from erivo.domains.identity.controller import router as identity
from erivo.domains.impact.controller import router as impact
from erivo.domains.ingest.buffer import EventBuffer
from erivo.domains.ingest.controller import IngestController
from erivo.domains.investigation.controller import router as investigation
from erivo.domains.issues.controller import router as issues
from erivo.domains.organizations.controller import router as organizations
from erivo.domains.outcomes.controller import router as outcomes
from erivo.domains.performance.controller import router as performance
from erivo.domains.projects.controller import router as projects
from erivo.domains.releases.controller import router as releases
from erivo.domains.scim.controller import router as scim
from erivo.domains.sso.controller import router as sso
from erivo.domains.suspects.controller import router as suspects
from erivo.domains.teams.controller import router as teams
from erivo.domains.telemetry.controller import router as telemetry
from erivo.domains.timeline.controller import router as timeline
from erivo.runners.lifecycle import running


def operation_id(route: Any) -> str:
    tags = getattr(route, "tags", None) or ["system"]
    checksum = abs(zlib.crc32(route.path.encode()))
    return f"{tags[0]}_{route.name}_{checksum}"


class SinglePageFiles(StaticFiles):
    async def get_response(self, path: str, scope: Any) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            reserved = {"api", "health", "webhook", "metrics", "docs"}
            parts = path.split("/")
            release_page = len(parts) >= 4 and parts[0] == "o" and parts[2] == "releases"
            if (
                error.status_code != 404
                or ("." in parts[-1] and not release_page)
                or parts[0] in reserved
            ):
                raise
            return await super().get_response("index.html", scope)


class ManagementCors:
    def __init__(self, app: Any, settings: Settings) -> None:
        self._app = app
        self._cors = CORSMiddleware(
            app,
            allow_origins=settings.FRONTEND_ORIGINS,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["Link"],
        )

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        parts = path.split("/")
        raw = (
            len(parts) >= 4
            and parts[1] == "api"
            and parts[2].isdigit()
            and parts[2] != "0"
            and parts[3] in ("envelope", "store", "security")
        )
        target = self._app if raw else self._cors
        await target(scope, receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    container = create_container(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        async with running(container) as active:
            app.state.container = active
            app.state.ingest = await active.get(IngestController)
            yield

    app = FastAPI(
        title="Erivo",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.ENABLE_DOCS else None,
        openapi_url="/openapi.json" if settings.ENABLE_DOCS else None,
        redoc_url=None,
        generate_unique_id_function=operation_id,
    )

    # Match SDK traffic before scanning the management routes under /api/0.
    def raw_endpoint(kind: str) -> Any:
        async def endpoint(request: Request) -> Any:
            request.path_params["kind"] = kind
            return await request.app.state.ingest(request)

        return endpoint

    for kind in ("envelope", "store", "security"):
        for suffix in ("", "/"):
            app.router.routes.append(
                Route(
                    f"/api/{{project_id:int}}/{kind}{suffix}",
                    raw_endpoint(kind),
                    methods=["POST", "OPTIONS"],
                )
            )

    for router in (
        identity,
        organizations,
        projects,
        issues,
        events,
        releases,
        alerts,
        dashboard,
        outcomes,
        telemetry,
        scim,
        performance,
        sso,
        cron,
        fingerprints,
        impact,
        suspects,
        autofix,
        autofix_cluster,
        investigation,
        discover,
        audit,
        timeline,
        teams,
    ):
        app.include_router(router, prefix="/api/0")
    app.include_router(autofix_gateway)
    app.include_router(live_router)
    install_errors(app)
    setup_dishka(container=container, app=app)
    app.add_middleware(ManagementCors, settings=settings)

    health = APIRouter(route_class=DishkaRoute, tags=["system"])

    @health.post("/webhook/alerts", include_in_schema=False)
    async def alert_webhook() -> dict[str, bool]:
        return {"ok": True}

    @health.get("/health/live")
    async def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @health.get("/health/ready", response_model=None)
    async def health_ready(request: Request) -> dict[str, str] | JSONResponse:
        active = cast("AsyncContainer", request.app.state.container)
        database = await active.get(Database)
        redis = await active.get(Redis)
        try:
            async with database.session() as session:
                from sqlalchemy import text

                await session.execute(text("SELECT 1"))
            await redis.ping()
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ok"}

    @health.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> PlainTextResponse:
        if not settings.METRICS_TOKEN or not hmac.compare_digest(
            request.headers.get("authorization", ""),
            f"Bearer {settings.METRICS_TOKEN}",
        ):
            raise DomainError(401, "unauthorized", "Metrics token required")
        active = cast("AsyncContainer", request.app.state.container)
        buffer = await active.get(EventBuffer)
        stats = await buffer.stats()
        stats["high_watermark"] = settings.INGEST_BUFFER_HIGH_WATERMARK
        values = (
            generate_latest().decode()
            + "\n"
            + "".join(f"erivo_stream_{key} {value}\n" for key, value in stats.items())
        )
        return PlainTextResponse(values, media_type=CONTENT_TYPE_LATEST)

    @health.get("/api/0/")
    async def api_root() -> dict[str, Any]:
        return {"version": "0", "auth": None}

    app.include_router(health)

    static_directory = Path(__file__).resolve().parent.parent / "static"
    if static_directory.is_dir():
        app.mount("/", SinglePageFiles(directory=static_directory, html=True), name="ui")
    else:

        @app.get("/", include_in_schema=False)
        async def root() -> PlainTextResponse:
            return PlainTextResponse(
                "Frontend is not built. Run `npm run build` in frontend.",
                status_code=503,
            )

    return app
