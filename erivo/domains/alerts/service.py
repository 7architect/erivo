import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
from redis.asyncio import Redis

from erivo.api.errors import DomainError, not_found
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.alerts.channels import channel
from erivo.domains.alerts.filters import EventFilters
from erivo.domains.alerts.models import AlertRule
from erivo.domains.alerts.repository import DELIVERY_CHANNEL, AlertRepository, OutboxEvent
from erivo.domains.alerts.schemas import CHANNEL_CREDENTIALS, DeliveryOut, RuleIn, action_id
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.telemetry.statistics import StatisticsRepository

logger = logging.getLogger(__name__)


class AlertService:
    def __init__(
        self,
        database: Database,
        redis: Redis,
        settings: Settings,
        http_client: httpx.AsyncClient,
        secrets: SecretBox,
    ) -> None:
        self._database = database
        self._redis = redis
        self._settings = settings
        self._http = http_client
        self._secrets = secrets

    async def list_rules(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
    ) -> list[AlertRule]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            return await AlertRepository(session).list_rules(project.id)

    async def create_rule(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        body: RuleIn,
    ) -> AlertRule:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            return await AlertRepository(session).create_rule(
                project.id,
                rule_values(body, self._secrets),
            )

    async def get_rule(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        rule_id: int,
    ) -> AlertRule:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            rule = await AlertRepository(session).get_rule(project.id, rule_id)
            if rule is None:
                raise not_found()
            return rule

    async def update_rule(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        rule_id: int,
        body: RuleIn,
    ) -> AlertRule:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            repository = AlertRepository(session)
            current = await repository.get_rule(project.id, rule_id, lock=True)
            if current is None:
                raise not_found()
            values = rule_values(body, self._secrets, current)
            await repository.identify_pending_channels(
                rule_id,
                [action_id(rule_id, index, action) for index, action in enumerate(current.actions)],
            )
            rule = await repository.update_rule(
                project.id,
                rule_id,
                values,
            )
            if rule is None:
                raise not_found()
            return rule

    async def delete_rule(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        rule_id: int,
    ) -> None:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            await AlertRepository(session).delete_rule(project.id, rule_id)

    async def deliveries(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        limit: int = 100,
    ) -> list[DeliveryOut]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            rows = await AlertRepository(session).deliveries(project.id, limit)
        return [
            DeliveryOut(
                id=delivery.id,
                rule_id=delivery.rule_id,
                rule_name=rule_name,
                status=delivery.status,
                attempts=delivery.attempts,
                error=delivery.error,
                created_at=delivery.created_at,
                payload={
                    key: value for key, value in delivery.payload.items() if key != DELIVERY_CHANNEL
                },
            )
            for delivery, rule_name in rows
        ]

    async def test_rule(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        rule_id: int,
    ) -> None:
        rule = await self.get_rule(user, organization_ref, project_ref, rule_id)
        for action in rule.actions:
            try:
                await self._send(
                    action,
                    {"kind": "test", "project_id": rule.project_id, "title": rule.name},
                )
            except Exception as exc:
                raise DomainError(
                    502,
                    "delivery_failed",
                    type(exc).__name__,
                ) from exc

    async def _send(self, stored_action: dict[str, Any], payload: dict[str, Any]) -> None:
        action = self._secrets.decrypt_action(stored_action)
        if action["type"] == "telegram":
            async with self._database.session() as session:
                context = await AlertRepository(session).notification_context(
                    payload["project_id"], payload.get("issue_id")
                )
            payload = {**payload, **context}
        await channel(self._settings, action, self._http).send(payload)

    async def dispatch_outbox(self, task: Any | None = None) -> None:
        async with self._database.transaction() as session:
            repository = AlertRepository(session)
            events = await repository.pending_outbox()
            for event in events:
                await self._dispatch_event(repository, event)
                await repository.mark_outbox_processed(event.id)

        if task is None:
            await self.deliver_pending()
            return

        async with self._database.session() as session:
            pending = await AlertRepository(session).pending_delivery_ids()
        for delivery_id in pending:
            try:
                await task.configure(queueing_lock=f"delivery:{delivery_id}").defer_async(
                    delivery_id=delivery_id
                )
            except Exception as exc:
                if type(exc).__name__ != "AlreadyEnqueued":
                    raise

    async def deliver_pending(self) -> None:
        async with self._database.session() as session:
            pending = await AlertRepository(session).pending_delivery_ids()
        for delivery_id in pending:
            try:
                await self.deliver(delivery_id)
            except Exception:
                logger.exception("alert_delivery_failed", extra={"delivery_id": delivery_id})

    async def _dispatch_event(
        self,
        repository: AlertRepository,
        event: OutboxEvent,
    ) -> None:
        rules = await repository.rules_for(event.project_id, event.kind)
        for rule in rules:
            if event.status == "ignored":
                continue
            filters = EventFilters.parse(rule.filters)
            if filters is None or not self._matches_trigger(filters, event):
                continue
            if await self._cooling_down(repository, rule, event.issue_id):
                continue
            await self._queue_actions(repository, rule, event)

    async def _cooling_down(
        self, repository: AlertRepository, rule: AlertRule, issue_id: int | None
    ) -> bool:
        seconds = (
            max(rule.cooldown, 60) if rule.kind in {"metric", "event_frequency"} else rule.cooldown
        )
        return await repository.cooling_down(
            rule.id, issue_id, datetime.now(UTC) - timedelta(seconds=seconds)
        )

    async def _trigger(self, rule: AlertRule, issue_id: int | None) -> None:
        async with self._database.transaction() as session:
            repository = AlertRepository(session)
            current = await repository.get_rule(rule.project_id, rule.id, lock=True)
            if (
                not current
                or not current.is_active
                or (current.kind, current.window_minutes, current.filters, current.threshold)
                != (rule.kind, rule.window_minutes, rule.filters, rule.threshold)
            ):
                return
            if await self._cooling_down(repository, current, issue_id):
                return
            event = await repository.triggered_event(current, issue_id)
            if event is not None:
                await self._queue_actions(repository, current, event)

    async def _queue_actions(
        self, repository: AlertRepository, rule: AlertRule, event: OutboxEvent
    ) -> None:
        title = event.title
        level = event.level
        if event.kind == "metric":
            title = title or f"Metric alert: {rule.name}"
            level = level or "error"
        payload = {
            "id": event.id,
            "project_id": event.project_id,
            "issue_id": event.issue_id,
            "kind": event.kind,
            "title": title,
            "level": level,
        }
        for index, action in enumerate(rule.actions):
            await repository.insert_delivery(
                rule.id,
                event.id,
                index,
                {**payload, DELIVERY_CHANNEL: action_id(rule.id, index, action)},
            )

    @staticmethod
    def _matches_trigger(filters: EventFilters, event: OutboxEvent) -> bool:
        if not (filters.level or filters.environment or filters.tags):
            return True
        # Old outbox rows have no trigger snapshot: the issue's current metadata
        # cannot establish which event changed its state.
        return (
            event.tags is not None
            and (filters.level is None or filters.level == event.level)
            and (filters.environment is None or filters.environment == event.environment)
            and filters.matches_tags(event.tags)
        )

    async def deliver(self, delivery_id: int) -> None:
        async with self._database.transaction() as session:
            repository = AlertRepository(session)
            record = await repository.lock_delivery(delivery_id)
            if record is None:
                return
            await repository.increment_attempts(delivery_id)

        try:
            channel_id = record.payload.pop(DELIVERY_CHANNEL, None)
            if channel_id is None:
                stored_action = record.actions[record.action_index]
            else:
                stored_action = next(
                    (
                        item
                        for index, item in enumerate(record.actions)
                        if record.rule_id is not None
                        and action_id(record.rule_id, index, item) == channel_id
                    ),
                    None,
                )
                if stored_action is None:
                    raise ValueError("alert channel was removed")
            await self._send(stored_action, record.payload)
        except Exception as exc:
            async with self._database.transaction() as session:
                await AlertRepository(session).mark_failed(
                    delivery_id,
                    type(exc).__name__,
                )
            raise

        async with self._database.transaction() as session:
            await AlertRepository(session).mark_sent(delivery_id)

    async def check_metrics(self) -> None:
        async with self._database.session() as session:
            rules = await AlertRepository(session).metric_rules()
        now = datetime.now(UTC)
        for rule in rules:
            filters = EventFilters.parse(rule.filters)
            if filters is None or filters.level or filters.tags:
                continue
            since = now - timedelta(minutes=rule.window_minutes)
            async with self._database.session() as session:
                stats = await StatisticsRepository(session).transactions(
                    since, project_id=rule.project_id, environment=filters.environment
                )
            if not stats["count"]:
                continue
            metric = str(rule.filters.get("metric", "error_rate"))
            value = {
                "transactions": stats["count"],
                "error_rate": float(stats["error_rate"]) * 100,
                "p50_ms": stats["p50_ms"],
                "p95_ms": stats["p95_ms"],
                "p99_ms": stats["p99_ms"],
            }.get(metric)
            if value is not None and value >= rule.threshold:
                await self._trigger(rule, None)

    async def check_frequency(self) -> None:
        async with self._database.session() as session:
            rules = await AlertRepository(session).frequency_rules()

        now = datetime.now(UTC)
        for rule in rules:
            filters = EventFilters.parse(rule.filters)
            if filters is None:
                continue
            since = now - timedelta(minutes=rule.window_minutes)
            async with self._database.session() as session:
                targets = await AlertRepository(session).frequency_targets(
                    rule, filters, since, now
                )
            for issue_id in targets:
                await self._trigger(rule, issue_id)


def rule_values(
    body: RuleIn, secrets: SecretBox, current: AlertRule | None = None
) -> dict[str, Any]:
    previous = (
        {action_id(current.id, index, item): item for index, item in enumerate(current.actions)}
        if current is not None
        else {}
    )
    actions: list[dict[str, Any]] = []
    for action in body.actions:
        values = secrets.encrypt_action(
            action.model_dump(mode="json", exclude_none=True, by_alias=True)
        )
        if action.id is None:
            values["id"] = str(uuid4())
        else:
            original = previous.pop(str(action.id), None)
            if original is None or original.get("type") != action.type:
                raise DomainError(409, "stale_alert_channel", "Reload the alert and edit it again")
            for key in CHANNEL_CREDENTIALS:
                if key not in action.model_fields_set and key in original:
                    values[key] = original[key]
        actions.append(values)

    return {
        "name": body.name,
        "kind": body.kind,
        "filters": body.filters,
        "actions": actions,
        "cooldown": body.cooldown,
        "threshold": body.threshold,
        "window_minutes": body.window_minutes,
        "is_active": body.is_active,
    }
