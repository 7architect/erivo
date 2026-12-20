"""Project-scoped Kubernetes connections and smoke-test progress."""

import re
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.crypto import ENCRYPTED_PREFIX
from erivo.core.sql import insert_for, is_sqlite
from erivo.domains.autofix.models import AutoFixCluster
from erivo.domains.autofix.repository import AutoFixRepository


class ClusterRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, project_id: int) -> AutoFixCluster | None:
        return await self._session.get(AutoFixCluster, project_id)

    async def replace(self, cluster: AutoFixCluster) -> None:
        if not cluster.encrypted_credentials.startswith(ENCRYPTED_PREFIX):
            raise ValueError("Kubernetes credentials must be encrypted")
        if not re.fullmatch("[0-9a-f]{32}", cluster.smoke_id):
            raise ValueError("Invalid smoke check identifier")
        runs = AutoFixRepository(self._session)
        # Lock the parent even on a first connection with no existing config.
        config = await runs.config(cluster.project_id, lock=True)
        if config is not None:
            config.version += 1
        await runs.revoke(cluster.project_id)
        values = {
            "namespace": cluster.namespace,
            "service_account": cluster.service_account,
            "encrypted_credentials": cluster.encrypted_credentials,
            "smoke_id": cluster.smoke_id,
            "status": "checking",
            "reason": None,
            "updated_at": cluster.updated_at,
            "last_polled_at": None,
        }
        stmt = insert_for(self._session, AutoFixCluster).values(
            project_id=cluster.project_id, **values
        )
        stmt = stmt.on_conflict_do_update(index_elements=["project_id"], set_=values)
        await self._session.scalar(
            stmt.returning(AutoFixCluster).execution_options(populate_existing=True)
        )

    async def transition(
        self, project_id: int, smoke_id: str, status: str, reason: str | None
    ) -> bool:
        if status not in ("ready", "failed"):
            raise ValueError("Invalid smoke check outcome")
        stmt = (
            update(AutoFixCluster)
            .where(
                AutoFixCluster.project_id == project_id,
                AutoFixCluster.smoke_id == smoke_id,
                AutoFixCluster.status == "checking",
            )
            .values(
                status=status,
                reason=reason if status == "failed" else None,
                updated_at=datetime.now(UTC),
            )
            .returning(AutoFixCluster.project_id)
        )
        return await self._session.scalar(stmt) is not None

    async def checking(self, limit: int = 10) -> list[AutoFixCluster]:
        if limit <= 0:
            return []
        if is_sqlite(self._session):
            # Serialize pollers on Lite before reading, where FOR UPDATE has no effect.
            await self._session.execute(
                update(AutoFixCluster)
                .where(AutoFixCluster.project_id == 0)
                .values(status=AutoFixCluster.status)
            )
        query = (
            select(AutoFixCluster)
            .where(AutoFixCluster.status == "checking")
            .order_by(
                func.coalesce(AutoFixCluster.last_polled_at, AutoFixCluster.updated_at),
                AutoFixCluster.project_id,
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        pending = list(await self._session.scalars(query))
        now = datetime.now(UTC)
        for cluster in pending:
            cluster.last_polled_at = now
        return pending
