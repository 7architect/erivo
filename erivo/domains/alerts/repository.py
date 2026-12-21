import asyncio
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from typing import Any

from sqlalchemy import Row, case, delete, exists, func, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from erivo.core.sql import for_update, insert_for, is_sqlite
from erivo.domains.alerts.filters import EventFilters, legacy_event_tags
from erivo.domains.alerts.models import (
    AlertDelivery,
    AlertIncident,
    AlertIncidentTransition,
    AlertRule,
    NotificationOutbox,
    NotificationTrigger,
)
from erivo.domains.alerts.schemas import (
    IncidentEvaluation,
    IncidentStatus,
    TransitionType,
    action_id,
)
from erivo.domains.events.models import Event
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.organizations.models import Organization
from erivo.domains.projects.models import Project
from erivo.domains.projects.repository import legacy_event_fallback_allowed
from erivo.domains.telemetry.models import Transaction
from erivo.domains.telemetry.statistics import percentile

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
    environment: str | None = None
    tags: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    id: int
    created_at: datetime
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

    async def delete_rule(self, project_id: int, rule_id: int) -> bool:
        statement = (
            delete(AlertRule)
            .where(AlertRule.id == rule_id, AlertRule.project_id == project_id)
            .returning(AlertRule.id)
        )
        return await self._session.scalar(statement) is not None

    async def pending_outbox(self, limit: int = 100) -> list[OutboxEvent]:
        statement = for_update(
            select(
                NotificationOutbox,
                Issue.title,
                Issue.level,
                Issue.status,
                NotificationTrigger,
            )
            .outerjoin(Issue, Issue.id == NotificationOutbox.issue_id)
            .outerjoin(NotificationTrigger, NotificationTrigger.outbox_id == NotificationOutbox.id)
            .where(NotificationOutbox.processed_at.is_(None))
            .order_by(NotificationOutbox.id)
            .limit(limit),
            self._session,
            of=NotificationOutbox,
            skip_locked=True,
        )
        rows: Any = (await self._session.execute(statement)).all()
        events: list[OutboxEvent] = []
        for outbox, title, level, status, trigger in rows:
            events.append(
                OutboxEvent(
                    id=outbox.id,
                    project_id=outbox.project_id,
                    issue_id=outbox.issue_id,
                    kind=outbox.kind,
                    title=title or "",
                    level=trigger.level if trigger else level or "",
                    status=status or "",
                    environment=trigger.environment if trigger else None,
                    tags=trigger.tags if trigger else None,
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

    async def queue_uptime_transition(
        self, project_id: int, monitor_id: int, monitor_slug: str, name: str, status: str
    ) -> None:
        rules = await self.rules_for(project_id, "uptime")
        if not rules:
            return

        # Deliveries are already expanded, so the dispatcher only needs to send them.
        event = NotificationOutbox(
            project_id=project_id, kind="uptime", processed_at=datetime.now(UTC)
        )
        self._session.add(event)
        await self._session.flush()
        payload = {
            "id": event.id,
            "project_id": project_id,
            "issue_id": None,
            "kind": "uptime",
            "title": f"{name} is down" if status == "down" else f"{name} has recovered",
            "level": "error" if status == "down" else "info",
            "status": status,
            "monitor_id": monitor_id,
            "monitor_slug": monitor_slug,
        }
        for rule in rules:
            for index, action in enumerate(rule.actions):
                await self.insert_delivery(
                    rule.id,
                    event.id,
                    index,
                    {**payload, DELIVERY_CHANNEL: action_id(rule.id, index, action)},
                )

    async def queue_cron_transition(
        self,
        project_id: int,
        monitor_id: int,
        monitor_slug: str,
        name: str,
        environment: str,
        status: str,
        reason: str,
    ) -> None:
        rules = await self.rules_for(project_id, "cron")
        if not rules:
            return

        event = NotificationOutbox(
            project_id=project_id, kind="cron", processed_at=datetime.now(UTC)
        )
        self._session.add(event)
        await self._session.flush()
        outcome = f"failed: {reason}" if status == "failed" else "has recovered"
        payload = {
            "id": event.id,
            "project_id": project_id,
            "issue_id": None,
            "kind": "cron",
            "title": f"{name} ({environment}) {outcome}",
            "level": "error" if status == "failed" else "info",
            "status": status,
            "check_in_status": reason,
            "monitor_id": monitor_id,
            "monitor_slug": monitor_slug,
            "environment": environment,
        }
        for rule in rules:
            for index, action in enumerate(rule.actions):
                await self.insert_delivery(
                    rule.id,
                    event.id,
                    index,
                    {**payload, DELIVERY_CHANNEL: action_id(rule.id, index, action)},
                )

    async def mark_outbox_processed(self, outbox_id: int) -> None:
        await self._session.execute(
            update(NotificationOutbox)
            .where(NotificationOutbox.id == outbox_id)
            .values(processed_at=datetime.now(UTC))
        )
        await self._session.execute(
            delete(NotificationTrigger).where(NotificationTrigger.outbox_id == outbox_id)
        )

    @staticmethod
    def _no_prior_incident_delivery() -> ColumnElement[bool]:
        earlier = aliased(AlertDelivery)
        incident_id = AlertDelivery.payload["incident_id"].as_string()
        return ~exists().where(
            earlier.rule_id == AlertDelivery.rule_id,
            earlier.id < AlertDelivery.id,
            earlier.status == "pending",
            earlier.payload["incident_id"].as_string() == incident_id,
            earlier.payload[DELIVERY_CHANNEL].as_string()
            == AlertDelivery.payload[DELIVERY_CHANNEL].as_string(),
            earlier.outbox_id != AlertDelivery.outbox_id,
        )

    async def pending_delivery_ids(self, limit: int = 100) -> list[int]:
        statement = (
            select(AlertDelivery.id)
            .where(AlertDelivery.status == "pending", self._no_prior_incident_delivery())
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
                self._no_prior_incident_delivery(),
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
            created_at=delivery.created_at,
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

    async def evaluation_rules(self, kind: str) -> list[tuple[int, int]]:
        rows = await self._session.execute(
            select(AlertRule.id, AlertRule.project_id)
            .where(AlertRule.kind == kind, AlertRule.is_active.is_(True))
            .order_by(AlertRule.id)
        )
        return [(rule_id, project_id) for rule_id, project_id in rows]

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

    async def lock_evaluation_rule(self, project_id: int, rule_id: int) -> AlertRule | None:
        if is_sqlite(self._session):
            # SQLite ignores FOR UPDATE. Acquire the writer lock before taking any read snapshot.
            await self._session.execute(
                update(AlertRule)
                .where(AlertRule.project_id == project_id, AlertRule.id == rule_id)
                .values(is_active=AlertRule.is_active)
            )
        return await self.get_rule(project_id, rule_id, lock=True)

    async def incidents(
        self,
        project_id: int,
        status: IncidentStatus | None,
        rule_id: int | None,
        before: int | None,
        limit: int,
    ) -> list[AlertIncident]:
        statement = select(AlertIncident).where(AlertIncident.project_id == project_id)
        if status == "open":
            statement = statement.where(AlertIncident.recovered_at.is_(None))
        elif status == "recovered":
            statement = statement.where(AlertIncident.recovered_at.is_not(None))
        if rule_id is not None:
            statement = statement.where(AlertIncident.rule_id == rule_id)
        if before is not None:
            statement = statement.where(AlertIncident.id < before)
        return list(
            (
                await self._session.scalars(
                    statement.order_by(AlertIncident.id.desc()).limit(limit)
                )
            ).all()
        )

    async def incident_with_history(
        self, project_id: int, incident_id: int
    ) -> tuple[AlertIncident, list[AlertIncidentTransition]] | None:
        ordering = case(
            (AlertIncidentTransition.type == "open", 0),
            (AlertIncidentTransition.type == "escalated", 1),
            else_=2,
        )
        rows = (
            await self._session.execute(
                select(AlertIncident, AlertIncidentTransition)
                .join(
                    AlertIncidentTransition, AlertIncidentTransition.incident_id == AlertIncident.id
                )
                .where(AlertIncident.project_id == project_id, AlertIncident.id == incident_id)
                .order_by(AlertIncidentTransition.at, ordering)
            )
        ).all()
        if not rows:
            return None
        return rows[0][0], [transition for _, transition in rows]

    async def open_incidents(self, rule_id: int) -> dict[int | None, AlertIncident]:
        rows = await self._session.scalars(
            select(AlertIncident).where(
                AlertIncident.rule_id == rule_id, AlertIncident.recovered_at.is_(None)
            )
        )
        return {incident.issue_id: incident for incident in rows}

    async def active_issue_ids(self, project_id: int, issue_ids: set[int]) -> set[int]:
        active: set[int] = set()
        for batch in batched(issue_ids, 1000, strict=False):
            rows = await self._session.scalars(
                select(Issue.id).where(
                    Issue.project_id == project_id, Issue.id.in_(batch), Issue.status != "ignored"
                )
            )
            active.update(rows)
        return active

    async def open_incident(
        self,
        rule: AlertRule,
        issue_id: int | None,
        evaluation: IncidentEvaluation,
        escalation_due_at: datetime | None,
    ) -> AlertIncident:
        incident = AlertIncident(
            project_id=rule.project_id,
            rule_id=rule.id,
            rule_name=rule.name,
            issue_id=issue_id,
            kind=rule.kind,
            opened_at=evaluation.at,
            escalation_due_at=escalation_due_at,
            evaluation=evaluation.model_dump(mode="json"),
        )
        self._session.add(incident)
        await self._session.flush()
        return incident

    def record_transition(
        self, incident: AlertIncident, transition: TransitionType, reason: str, now: datetime
    ) -> None:
        if transition == "recovered":
            incident.recovered_at = now
        if transition != "open":
            incident.escalation_due_at = None
        self._session.add(
            AlertIncidentTransition(
                incident_id=incident.id,
                type=transition,
                at=now,
                reason=reason,
                evaluation=incident.evaluation,
            )
        )

    async def queue_incident_transition(
        self,
        rule: AlertRule,
        incident: AlertIncident,
        transition: TransitionType,
        now: datetime,
    ) -> None:
        # The issue reference is a snapshot in the payload. Do not cascade these
        # deliveries away if retention or a merge deletes the issue.
        event = NotificationOutbox(
            project_id=rule.project_id,
            kind=incident.kind,
            processed_at=now,
        )
        self._session.add(event)
        await self._session.flush()
        payload = {
            "id": event.id,
            "project_id": incident.project_id,
            "issue_id": incident.issue_id,
            "incident_id": incident.id,
            "rule_id": rule.id,
            "kind": incident.kind,
            "title": f"{rule.name}: {transition.capitalize()}",
            "level": "info" if transition == "recovered" else "error",
            "transition": transition,
            "status": incident.status,
            "evaluation": incident.evaluation,
        }
        for index, action in enumerate(rule.actions):
            await self.insert_delivery(
                rule.id,
                event.id,
                index,
                {**payload, DELIVERY_CHANNEL: action_id(rule.id, index, action)},
            )

    async def evaluation_values(
        self, rule: AlertRule, filters: EventFilters, since: datetime, until: datetime
    ) -> Mapping[int | None, float | None]:
        if rule.kind == "metric":
            return {None: await self.metric_value(rule, filters, since, until)}
        counts = await self.frequency_counts(rule, filters, since, until)
        if rule.filters.get("scope") == "project":
            counts.setdefault(None, 0)
        return counts

    async def frequency_counts(
        self, rule: AlertRule, filters: EventFilters, since: datetime, until: datetime
    ) -> Counter[int | None]:
        project_wide = rule.filters.get("scope") == "project"
        counts: Counter[int | None] = Counter()
        for model in (IssueOccurrence, Event):
            conditions = self._frequency_conditions(model, rule, filters, since, until)
            if model is Event and filters.tags:
                rows = await self._session.stream(
                    select(Event.issue_id, Event.payload).where(*conditions)
                )
                try:
                    async for batch in rows.partitions(100):
                        counts.update(
                            await asyncio.to_thread(_legacy_counts, batch, filters, project_wide)
                        )
                finally:
                    await rows.close()
            elif project_wide:
                count = await self._session.scalar(
                    select(func.count()).select_from(model).where(*conditions)
                )
                if count:
                    counts[None] += count
            else:
                rows = await self._session.execute(
                    select(model.issue_id, func.count()).where(*conditions).group_by(model.issue_id)
                )
                counts.update({issue_id: count for issue_id, count in rows})
        return counts

    def _frequency_conditions(
        self,
        model: type[IssueOccurrence] | type[Event],
        rule: AlertRule,
        filters: EventFilters,
        since: datetime,
        until: datetime,
    ) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = [
            model.project_id == rule.project_id,
            model.received_at >= since,
            model.received_at < until,
        ]
        if filters.level is not None:
            conditions.append(model.level == filters.level)
        if filters.environment is not None:
            conditions.append(model.environment == filters.environment)
        if model is IssueOccurrence:
            if is_sqlite(self._session):
                # Compare literal keys instead of interpolating them into a JSON path.
                tags = func.json_each(IssueOccurrence.tags).table_valued("key", "value")
                conditions.extend(
                    exists().where(tags.c.key == key, tags.c.value == value)
                    for key, value in filters.tags.items()
                )
            else:
                conditions.extend(
                    IssueOccurrence.tags[key].as_string() == value
                    for key, value in filters.tags.items()
                )
        else:
            # A sampled row is only a fallback if there is no fact for that event,
            # regardless of whether the fact would match the filters.
            conditions.extend(
                (
                    legacy_event_fallback_allowed(rule.project_id),
                    ~select(IssueOccurrence.event_id)
                    .where(
                        IssueOccurrence.project_id == Event.project_id,
                        IssueOccurrence.event_id == Event.event_id,
                    )
                    .exists(),
                )
            )
        return conditions

    async def frequency_users(
        self,
        rule: AlertRule,
        filters: EventFilters,
        since: datetime,
        until: datetime,
        issue_id: int | None,
    ) -> int | None:
        # Only sampled Event rows carry a user key; occurrences still control the filters.
        keys: list[ColumnElement[bool]] = [Event.user_key.is_not(None)]
        if issue_id is not None:
            keys.append(Event.issue_id == issue_id)
        current = (
            select(Event.user_key)
            .join(
                IssueOccurrence,
                (IssueOccurrence.project_id == Event.project_id)
                & (IssueOccurrence.event_id == Event.event_id)
                & (IssueOccurrence.received_at == Event.received_at),
            )
            .where(*keys, *self._frequency_conditions(IssueOccurrence, rule, filters, since, until))
        )
        legacy = select(Event.user_key).where(
            *keys, *self._frequency_conditions(Event, rule, filters, since, until)
        )
        if not filters.tags:
            source = union_all(current, legacy).subquery()
            count = await self._session.scalar(select(func.count(func.distinct(source.c.user_key))))
            return count or None
        # Legacy tags live in the compressed payload. Do not count identities on rows
        # that only happen to share an issue with matching rows.
        users = set((await self._session.scalars(current.distinct())).all())
        rows = await self._session.stream(legacy.add_columns(Event.payload))
        try:
            async for batch in rows.partitions(100):
                users.update(await asyncio.to_thread(_legacy_users, batch, filters))
        finally:
            await rows.close()
        return len(users) or None

    async def metric_value(
        self, rule: AlertRule, filters: EventFilters, since: datetime, until: datetime
    ) -> float | None:
        conditions = [
            Transaction.project_id == rule.project_id,
            Transaction.started_at >= since,
            Transaction.started_at < until,
        ]
        if filters.environment is not None:
            conditions.append(Transaction.environment == filters.environment)
        metric = rule.filters.get("metric", "error_rate")
        if metric == "transactions":
            count = await self._session.scalar(
                select(func.count()).select_from(Transaction).where(*conditions)
            )
            return float(count) if count else None
        if metric == "error_rate":
            error = case((Transaction.status.not_in(["ok", ""]), 100.0), else_=0.0)
            value = await self._session.scalar(select(func.avg(error)).where(*conditions))
            return float(value) if value is not None else None
        if metric in ("p50_ms", "p95_ms", "p99_ms"):
            duration = Transaction.duration_ms
            ranked = (
                select(
                    duration.label("value"),
                    func.count().over().label("samples"),
                    func.row_number().over(order_by=duration).label("position"),
                )
                .where(*conditions, duration.is_not(None))
                .subquery()
            )
            value = await self._session.scalar(select(percentile(ranked, int(metric[1:3]))))
            return float(value) if value is not None else None
        return None


def _legacy_counts(
    rows: Sequence[Row[int, bytes]], filters: EventFilters, project_wide: bool
) -> Counter[int | None]:
    return Counter(
        None if project_wide else issue_id
        for issue_id, payload in rows
        if filters.matches_tags(legacy_event_tags(payload))
    )


def _legacy_users(rows: Sequence[Row[str, bytes]], filters: EventFilters) -> set[str]:
    return {
        user_key for user_key, payload in rows if filters.matches_tags(legacy_event_tags(payload))
    }
