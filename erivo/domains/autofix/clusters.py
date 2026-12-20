"""Install a project runtime with an authenticated bootstrap ServiceAccount."""

import asyncio
import hmac
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import orjson

from erivo.adapters.autofix.connection import connection
from erivo.adapters.autofix.kubeconfig import Credentials, parse_kubeconfig
from erivo.adapters.autofix.kubernetes import (
    KubernetesBackend,
    KubernetesConfig,
    kubernetes_backend,
)
from erivo.adapters.autofix.provision import provision, smoke_status, worker_token
from erivo.api.errors import DomainError, forbidden
from erivo.core.crypto import ENCRYPTED_PREFIX, SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.audit.models import AuditEvent, AuditField
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.autofix.cluster_repository import ClusterRepository
from erivo.domains.autofix.cluster_schemas import KubernetesIn, KubernetesOut
from erivo.domains.autofix.models import AutoFixCluster
from erivo.domains.autofix.runtime import ExecutionError
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.investigation.evidence import as_utc
from erivo.domains.projects.access import ProjectAccess

logger = logging.getLogger(__name__)


def _view(user: AuthenticatedUser, row: AutoFixCluster | None) -> KubernetesOut:
    manage = user.is_superuser and bool({"*", "project:admin"}.intersection(user.scopes))
    if row is None:
        return KubernetesOut(status="unconfigured", can_manage=manage)
    return KubernetesOut.model_validate(
        {
            "status": row.status,
            "reason": row.reason,
            "service_account": row.service_account,
            "namespace": row.namespace,
            "can_manage": manage,
        }
    )


class AutoFixClusters:
    def __init__(self, database: Database, settings: Settings, secrets: SecretBox) -> None:
        self.db = database
        self.settings = settings
        self.box = secrets

    def _owner(self, project_id: int) -> str:
        return hmac.digest(
            self.settings.SECRET_KEY.encode(), f"autofix:namespace:{project_id}".encode(), "sha256"
        ).hex()[:32]

    async def get(self, user: AuthenticatedUser, org: str, project: str) -> KubernetesOut:
        async with self.db.session() as session:
            target = await ProjectAccess(session).require(user, org, project, write=True)
            return _view(user, await ClusterRepository(session).get(target.id))

    async def connect(
        self, user: AuthenticatedUser, org: str, project: str, body: KubernetesIn
    ) -> KubernetesOut:
        if not user.is_superuser:
            raise forbidden()
        if len(self.settings.SECRET_KEY.strip()) < 32:
            raise DomainError(503, "autofix_unavailable", "A private SECRET_KEY is required")
        async with self.db.session() as session:
            target = await ProjectAccess(session).require(user, org, project, write=True)
        if body.namespace == "default" or body.namespace.startswith("kube-"):
            raise DomainError(422, "kubernetes_invalid_namespace", "Use a dedicated namespace")
        smoke_id = uuid4().hex
        try:
            auth = await asyncio.to_thread(parse_kubeconfig, body.kubeconfig.get_secret_value())
            async with asyncio.timeout(45), connection(auth) as (client, account):
                await provision(
                    client,
                    body.namespace,
                    self._owner(target.id),
                    smoke_id,
                    gateway_url=self.settings.AUTOFIX_GATEWAY_URL,
                )
        except ExecutionError as exc:
            raise DomainError(
                503 if exc.retryable else 422, exc.reason, "Unable to provision Kubernetes"
            ) from None
        except TimeoutError:
            raise DomainError(504, "kubernetes_unavailable", "Kubernetes timed out") from None
        encrypted = self.box.encrypt(
            orjson.dumps(
                {
                    "server": auth.server,
                    "ca_pem": auth.ca_pem,
                    "token": auth.token.get_secret_value(),
                }
            ).decode()
        )
        row = AutoFixCluster(
            project_id=target.id,
            namespace=body.namespace,
            service_account=account,
            encrypted_credentials=encrypted,
            smoke_id=smoke_id,
            status="checking",
            updated_at=datetime.now(UTC),
        )
        async with self.db.transaction() as session:
            current = await ProjectAccess(session).require(user, org, project, write=True)
            if current.id != target.id:
                raise forbidden()
            await ClusterRepository(session).replace(row)
            AuditRepository(session).record(
                user,
                target.organization_id,
                AuditEvent.PROJECT_UPDATED,
                target.id,
                project_id=target.id,
                fields=(AuditField.SETTINGS,),
            )
        return _view(user, row)

    def _credentials(self, row: AutoFixCluster) -> Credentials:
        try:
            if not row.encrypted_credentials.startswith(ENCRYPTED_PREFIX):
                raise ValueError
            return Credentials.model_validate_json(self.box.decrypt(row.encrypted_credentials))
        except ValueError:
            raise ExecutionError("kubernetes_credentials") from None

    async def _poll(self, row: AutoFixCluster) -> None:
        reason = None
        try:
            if datetime.now(UTC) - as_utc(row.updated_at) > timedelta(minutes=4):
                raise ExecutionError("smoke_timeout")
            async with (
                asyncio.timeout(25),
                connection(self._credentials(row), row.service_account) as (client, _),
            ):
                status = await smoke_status(
                    client, row.namespace, self._owner(row.project_id), row.smoke_id
                )
            if status == "checking":
                return
            if status == "failed":
                reason = "smoke_failed"
        except TimeoutError:
            return
        except ExecutionError as exc:
            if exc.retryable:
                return
            status, reason = "failed", exc.reason
        async with self.db.transaction() as session:
            await ClusterRepository(session).transition(
                row.project_id, row.smoke_id, status, reason
            )

    async def check_pending(self) -> None:
        async with self.db.transaction() as session:
            pending = await ClusterRepository(session).checking()
        await asyncio.gather(*(self._poll(row) for row in pending))

    async def watch(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.check_pending()
            except Exception as exc:
                logger.error("autofix_smoke_error type=%s", type(exc).__name__)
            try:
                async with asyncio.timeout(5):
                    await stop.wait()
            except TimeoutError:
                pass

    @asynccontextmanager
    async def backend(
        self, project_id: int, default: KubernetesConfig
    ) -> AsyncGenerator[KubernetesBackend]:
        async with self.db.session() as session:
            row = await ClusterRepository(session).get(project_id)
        if row is None:
            async with kubernetes_backend(default, self.settings.AUTOFIX_CA_FILE) as backend:
                yield backend
            return
        if row.status != "ready":
            raise ExecutionError("kubernetes_not_ready")
        auth = self._credentials(row)
        config = KubernetesConfig.model_validate(
            {**default.model_dump(), "api_url": auth.server, "namespace": row.namespace}
        )
        async with connection(auth, row.service_account) as (client, _):

            async def issue() -> str:
                return await worker_token(
                    client, row.namespace, deployment_id=self._owner(project_id)
                )

            yield KubernetesBackend(config, client, issue_token=issue)
