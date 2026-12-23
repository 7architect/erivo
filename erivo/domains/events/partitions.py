import logging
import re
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.sql import is_sqlite
from erivo.domains.alerts.models import AlertDelivery, NotificationOutbox, NotificationTrigger
from erivo.domains.autofix.models import PATCH_TTL
from erivo.domains.autofix.repository import AutoFixRepository
from erivo.domains.events.models import Attachment, Event, EventReceipt
from erivo.domains.events.storage import create_storage
from erivo.domains.issues.models import Issue, IssueOccurrence, IssueStatBucket
from erivo.domains.outcomes.models import Outcome
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import (
    CheckIn,
    LogRecord,
    MetricPoint,
    ProfileRecord,
    ReplaySegment,
    Session,
    SessionAggregate,
    Transaction,
    UserReport,
)

PARTITION = re.compile(r"^events_(\d{8})$")
logger = logging.getLogger(__name__)


def partition_name(day: date) -> str:
    return f"events_{day.strftime('%Y%m%d')}"


def partition_days(today: date, ahead: int) -> list[date]:
    return [today + timedelta(days=offset) for offset in range(-1, ahead + 1)]


class PartitionManager:
    def __init__(self, database: Database, settings: Settings) -> None:
        self._database = database
        self._settings = settings

    async def maintain(self) -> None:
        async with self._database.session() as check:
            if is_sqlite(check):
                return
        today = datetime.now(UTC).date()
        async with self._database.transaction() as session:
            await session.execute(text("SELECT pg_advisory_xact_lock(850123)"))
            longest = await session.scalar(select(func.max(Project.retention_days)))
            cutoff = today - timedelta(days=max(longest or 0, self._settings.EVENT_RETENTION_DAYS))
            for day in partition_days(today, self._settings.PARTITION_AHEAD_DAYS):
                name = partition_name(day)
                end = day + timedelta(days=1)
                await session.execute(
                    text(
                        f"CREATE TABLE IF NOT EXISTS {name} "
                        "PARTITION OF events "
                        f"FOR VALUES FROM ('{day} 00:00:00+00') "
                        f"TO ('{end} 00:00:00+00')"
                    )
                )
            rows = (
                await session.execute(
                    text(
                        "SELECT c.relname AS name "
                        "FROM pg_inherits i "
                        "JOIN pg_class c ON c.oid=i.inhrelid "
                        "WHERE i.inhparent='events'::regclass"
                    )
                )
            ).all()
            for row in rows:
                name = row[0]
                match = PARTITION.fullmatch(name)
                if match and datetime.strptime(match[1], "%Y%m%d").date() < cutoff:
                    await session.execute(text(f"DROP TABLE {name}"))

    async def cleanup(self) -> None:
        now = datetime.now(UTC)
        days = func.coalesce(Project.retention_days, self._settings.EVENT_RETENTION_DAYS)
        async with self._database.session() as session:
            periods = list(await session.scalars(select(days).distinct()))
        for period in periods:
            async with self._database.transaction() as session:
                expired, deleted = await self._expire_period(session, now, period)
            if expired or deleted:
                logger.info(
                    "retention_committed days=%d deleted_rows=%s expired_attachment_keys=%d",
                    period,
                    deleted,
                    len(expired),
                )
            if expired:
                await self._remove_files(expired)

        issue_cutoff = now - timedelta(days=self._settings.ISSUE_RETENTION_DAYS)
        async with self._database.transaction() as session:
            await AutoFixRepository(session).expire_patches(now - PATCH_TTL)
            await session.execute(
                delete(AlertDelivery).where(AlertDelivery.created_at < issue_cutoff)
            )
            await session.execute(
                delete(NotificationOutbox).where(NotificationOutbox.processed_at < issue_cutoff)
            )

    async def _expire_period(
        self, session: AsyncSession, now: datetime, days: int
    ) -> tuple[set[str], dict[str, int]]:
        projects = select(Project.id).where(
            func.coalesce(Project.retention_days, self._settings.EVENT_RETENTION_DAYS) == days
        )
        cutoff = now - timedelta(days=days)
        issue_cutoff = now - timedelta(days=max(days, self._settings.ISSUE_RETENTION_DAYS))
        await session.execute(
            delete(NotificationTrigger)
            .where(
                exists().where(
                    NotificationOutbox.id == NotificationTrigger.outbox_id,
                    NotificationOutbox.project_id.in_(projects),
                    NotificationOutbox.created_at < cutoff,
                )
            )
            .execution_options(synchronize_session=False)
        )
        deleted: dict[str, int] = {}
        connection = await session.connection()
        for model in (
            LogRecord,
            CheckIn,
            Session,
            SessionAggregate,
            ProfileRecord,
            Transaction,
            UserReport,
            MetricPoint,
            ReplaySegment,
            EventReceipt,
            IssueOccurrence,
            Event,
        ):
            # Recording limits may shorten, but never extend, project retention.
            model_cutoff = cutoff
            if model is ReplaySegment and self._settings.REPLAY_RETENTION_DAYS:
                model_cutoff = now - timedelta(days=min(days, self._settings.REPLAY_RETENTION_DAYS))
            elif model is ProfileRecord and self._settings.PROFILE_RETENTION_DAYS:
                model_cutoff = now - timedelta(
                    days=min(days, self._settings.PROFILE_RETENTION_DAYS)
                )
            result = await connection.execute(
                delete(model).where(
                    model.project_id.in_(projects), model.received_at < model_cutoff
                )
            )
            if result.rowcount > 0:
                deleted[model.__tablename__] = result.rowcount
        await session.execute(
            delete(Outcome).where(Outcome.project_id.in_(projects), Outcome.bucket < cutoff)
        )
        await session.execute(
            delete(IssueStatBucket).where(
                IssueStatBucket.issue_id.in_(
                    select(Issue.id).where(Issue.project_id.in_(projects))
                ),
                IssueStatBucket.bucket < cutoff,
            )
        )
        await session.execute(
            delete(Issue).where(
                Issue.project_id.in_(projects),
                Issue.last_seen < issue_cutoff,
                ~select(Event.issue_id).where(Event.issue_id == Issue.id).exists(),
                ~select(IssueOccurrence.issue_id)
                .where(IssueOccurrence.issue_id == Issue.id)
                .exists(),
            )
        )
        stream_cutoff = f"{int(cutoff.timestamp() * 1000)}-0"
        expired = (
            delete(Attachment)
            .where(
                Attachment.project_id.in_(projects),
                func.substr(Attachment.stream_id, 14, 1) == "-",
                Attachment.stream_id < stream_cutoff,
            )
            .returning(Attachment.storage_key)
        )
        return set(await session.scalars(expired)), deleted

    async def _remove_files(self, keys: set[str]) -> None:
        if not keys:
            return
        storage = await create_storage(self._settings)
        pending = list(keys)
        for start in range(0, len(pending), 500):
            batch = pending[start : start + 500]
            async with self._database.session() as session:
                live = select(Attachment.storage_key).where(Attachment.storage_key.in_(batch))
                referenced = set(await session.scalars(live))
            for key in batch:
                if key not in referenced and key.startswith("attachments/"):
                    await storage.delete(key)
