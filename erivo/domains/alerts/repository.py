from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import for_update, insert_for
from erivo.domains.alerts.models import (
    AlertDelivery,
    AlertRule,
    NotificationOutbox,
)
from erivo.domains.issues.models import Issue, IssueTagValue
from erivo.domains.organizations.models import Organization
from erivo.domains.projects.models import Project

DELIVERY_CHANNEL = "_channel_id"


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    id: int
    project_id: int
    issue_id: int | None
    kind: str
    title: str
    level: str
    status: str


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    id: int
    rule_id: int | None
    action_index: int
    payload: dict[str, Any]
    actions: list[dict[str, Any]]


class AlertRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_rules(self, project_id: int) -> list[AlertRule]:
        statement = (
            select(AlertRule).where(AlertRule.project_id == project_id).order_by(AlertRule.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def get_rule(
        self, project_id: int, rule_id: int, *, lock: bool = False
    ) -> AlertRule | None:
        statement = select(AlertRule).where(
            AlertRule.id == rule_id,
            AlertRule.project_id == project_id,
        )
        if lock:
            statement = for_update(statement, self._session)
        return await self._session.scalar(statement)

    async def create_rule(self, project_id: int, values: dict[str, Any]) -> AlertRule:
        statement = (
            insert_for(self._session, AlertRule)
            .values(project_id=project_id, **values)
            .returning(AlertRule)
        )
        rule = await self._session.scalar(statement)
        if rule is None:
            raise RuntimeError("rule was not created")
        return rule

    async def update_rule(
        self,
        project_id: int,
        rule_id: int,
        values: dict[str, Any],
    ) -> AlertRule | None:
        statement = (
            update(AlertRule)
            .where(AlertRule.id == rule_id, AlertRule.project_id == project_id)
            .values(**values)
            .returning(AlertRule)
            .execution_options(populate_existing=True)
        )
        return await self._session.scalar(statement)

    async def delete_rule(self, project_id: int, rule_id: int) -> None:
        await self._session.execute(
            delete(AlertRule).where(
                AlertRule.id == rule_id,
                AlertRule.project_id == project_id,
            )
        )

    async def pending_outbox(self, limit: int = 100) -> list[OutboxEvent]:
        statement = for_update(
            select(
                NotificationOutbox,
                Issue.title,
                Issue.level,
                Issue.status,
            )
            .outerjoin(Issue, Issue.id == NotificationOutbox.issue_id)
            .where(NotificationOutbox.processed_at.is_(None))
            .order_by(NotificationOutbox.id)
            .limit(limit),
            self._session,
            of=NotificationOutbox,
            skip_locked=True,
        )
        rows: Any = (await self._session.execute(statement)).all()
        events: list[OutboxEvent] = []
        for row in rows:
            outbox = row[0]
            title = row[1] or ""
            level = row[2] or ""
            status = row[3] or ""
            events.append(
                OutboxEvent(
                    id=outbox.id,
                    project_id=outbox.project_id,
                    issue_id=outbox.issue_id,
                    kind=outbox.kind,
                    title=title,
                    level=level,
                    status=status,
                )
            )
        return events

    async def rules_for(self, project_id: int, kind: str) -> list[AlertRule]:
        statement = (
            select(AlertRule)
            .where(
                AlertRule.project_id == project_id,
                AlertRule.kind == kind,
                AlertRule.is_active.is_(True),
            )
            .order_by(AlertRule.id)
        )
        return list((await self._session.scalars(for_update(statement, self._session))).all())

    async def identify_pending_channels(self, rule_id: int, channels: list[str]) -> None:
        statement = select(AlertDelivery).where(
            AlertDelivery.rule_id == rule_id,
            AlertDelivery.status == "pending",
            AlertDelivery.payload[DELIVERY_CHANNEL].as_string().is_(None),
        )
        for delivery in await self._session.scalars(for_update(statement, self._session)):
            index = delivery.action_index
            delivery.payload = {
                **delivery.payload,
                DELIVERY_CHANNEL: channels[index] if 0 <= index < len(channels) else "",
            }

    async def has_tag(self, issue_id: int, key: str, value: str) -> bool:
        statement = select(IssueTagValue.issue_id).where(
            IssueTagValue.issue_id == issue_id,
            IssueTagValue.key == key,
            IssueTagValue.value == value,
        )
        return await self._session.scalar(statement) is not None

    async def notification_context(self, project_id: int, issue_id: int | None) -> dict[str, Any]:
        statement = (
            select(
                Organization.slug.label("organization_slug"),
                Project.slug.label("project_slug"),
                Issue.short_id.label("issue_number"),
                Issue.times_seen.label("occurrences"),
                Issue.culprit,
                Issue.last_release.label("release"),
            )
            .select_from(Project)
            .join(Organization, Organization.id == Project.organization_id)
            .outerjoin(Issue, (Issue.id == issue_id) & (Issue.project_id == Project.id))
            .where(Project.id == project_id)
        )
        row = (await self._session.execute(statement)).mappings().one_or_none()
        return dict(row) if row is not None else {}

    async def insert_delivery(
        self,
        rule_id: int,
        outbox_id: int,
        action_index: int,
        payload: dict[str, Any],
    ) -> None:
        statement = (
            insert_for(self._session, AlertDelivery)
            .values(
                rule_id=rule_id,
                outbox_id=outbox_id,
                action_index=action_index,
                payload=payload,
            )
            .on_conflict_do_nothing()
        )
        await self._session.execute(statement)

    async def mark_outbox_processed(self, outbox_id: int) -> None:
        await self._session.execute(
            update(NotificationOutbox)
            .where(NotificationOutbox.id == outbox_id)
            .values(processed_at=datetime.now(UTC))
        )

    async def pending_delivery_ids(self, limit: int = 100) -> list[int]:
        statement = (
            select(AlertDelivery.id)
            .where(AlertDelivery.status == "pending")
            .order_by(AlertDelivery.id)
            .limit(limit)
        )
        return list((await self._session.scalars(statement)).all())

    async def lock_delivery(self, delivery_id: int) -> DeliveryRecord | None:
        statement = for_update(
            select(AlertDelivery, AlertRule.actions)
            .join(AlertRule, AlertRule.id == AlertDelivery.rule_id)
            .where(
                AlertDelivery.id == delivery_id,
                AlertDelivery.status == "pending",
            ),
            self._session,
            of=AlertDelivery,
        )
        row: Any = (await self._session.execute(statement)).first()
        if row is None:
            return None
        delivery = row[0]
        actions = row[1]
        return DeliveryRecord(
            id=delivery.id,
            rule_id=delivery.rule_id,
            action_index=delivery.action_index,
            payload=delivery.payload,
            actions=actions,
        )

    async def increment_attempts(self, delivery_id: int) -> None:
        await self._session.execute(
            update(AlertDelivery)
            .where(AlertDelivery.id == delivery_id)
            .values(attempts=AlertDelivery.attempts + 1)
        )

    async def mark_sent(self, delivery_id: int) -> None:
        await self._session.execute(
            update(AlertDelivery)
            .where(AlertDelivery.id == delivery_id)
            .values(status="sent", error=None)
        )

    async def mark_failed(self, delivery_id: int, error: str) -> None:
        await self._session.execute(
            update(AlertDelivery)
            .where(AlertDelivery.id == delivery_id)
            .values(
                error=error,
                status=case(
                    (AlertDelivery.attempts >= 5, "failed"),
                    else_="pending",
                ),
            )
        )

    async def deliveries(
        self,
        project_id: int,
        limit: int,
    ) -> list[tuple[AlertDelivery, str]]:
        statement = (
            select(AlertDelivery, AlertRule.name)
            .join(AlertRule, AlertRule.id == AlertDelivery.rule_id)
            .where(AlertRule.project_id == project_id)
            .order_by(AlertDelivery.id.desc())
            .limit(limit)
        )
        rows = (await self._session.execute(statement)).all()
        return [(row[0], row[1]) for row in rows]

    async def metric_rules(self) -> list[AlertRule]:
        statement = (
            select(AlertRule)
            .where(
                AlertRule.kind == "metric",
                AlertRule.is_active.is_(True),
            )
            .order_by(AlertRule.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def cooling_down(self, rule_id: int, issue_id: int | None, since: datetime) -> bool:
        statement = (
            select(AlertDelivery.id)
            .join(NotificationOutbox, NotificationOutbox.id == AlertDelivery.outbox_id)
            .where(
                AlertDelivery.rule_id == rule_id,
                AlertDelivery.created_at >= since,
                NotificationOutbox.issue_id == issue_id,
            )
            .limit(1)
        )
        return await self._session.scalar(statement) is not None

    async def frequency_rules(self) -> list[AlertRule]:
        statement = (
            select(AlertRule)
            .where(
                AlertRule.kind == "event_frequency",
                AlertRule.is_active.is_(True),
            )
            .order_by(AlertRule.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def triggered_event(self, rule: AlertRule, issue_id: int | None) -> OutboxEvent | None:
        title = level = status = ""
        if issue_id is not None:
            issue = await self._session.scalar(
                select(Issue).where(Issue.id == issue_id, Issue.project_id == rule.project_id)
            )
            if issue is None or issue.status == "ignored":
                return None
            title, level, status = issue.title, issue.level, issue.status
        event = NotificationOutbox(
            project_id=rule.project_id,
            issue_id=issue_id,
            kind=rule.kind,
            processed_at=datetime.now(UTC),
        )
        self._session.add(event)
        await self._session.flush()
        return OutboxEvent(event.id, rule.project_id, issue_id, rule.kind, title, level, status)
