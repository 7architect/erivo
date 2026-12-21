import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
from pydantic import ValidationError
from redis.asyncio import Redis

from erivo.api.errors import DomainError, not_found
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.alerts.channels import channel
from erivo.domains.alerts.filters import EventFilters
from erivo.domains.alerts.models import AlertIncident, AlertRule
from erivo.domains.alerts.repository import DELIVERY_CHANNEL, AlertRepository, OutboxEvent
from erivo.domains.alerts.schemas import (
    CHANNEL_CREDENTIALS,
    DeliveryOut,
    IncidentCondition,
    IncidentDetailOut,
    IncidentEvaluation,
    IncidentOut,
    IncidentStatus,
    IncidentTransitionOut,
    RuleIn,
    TransitionType,
    action_id,
)
from erivo.domains.audit.models import AuditEvent
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.access import ProjectAccess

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
            rule = await AlertRepository(session).create_rule(
                project.id,
                rule_values(body, self._secrets),
            )
            AuditRepository(session).record(
                user,
                project.organization_id,
                AuditEvent.ALERT_CREATED,
                rule.id,
                project_id=project.id,
            )
            return rule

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
            current = await repository.lock_evaluation_rule(project.id, rule_id)
            if current is None:
                raise not_found()
            values = rule_values(body, self._secrets, current)
            if current.kind in {"metric", "event_frequency"}:
                reason = None
                if not body.is_active:
                    reason = "rule_disabled"
                elif (current.kind, current.window_minutes, current.threshold, current.filters) != (
                    body.kind,
                    body.window_minutes,
                    body.threshold,
                    body.filters,
                ):
                    reason = "rule_changed"
                if reason is not None:
                    now = datetime.now(UTC)
                    for incident in (await repository.open_incidents(current.id)).values():
                        repository.record_transition(incident, "recovered", reason, now)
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
            AuditRepository(session).record(
                user,
                project.organization_id,
                AuditEvent.ALERT_UPDATED,
                rule.id,
                project_id=project.id,
            )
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
            repository = AlertRepository(session)
            current = await repository.lock_evaluation_rule(project.id, rule_id)
            if current is None:
                return
            if current.kind in {"metric", "event_frequency"}:
                now = datetime.now(UTC)
                for incident in (await repository.open_incidents(current.id)).values():
                    repository.record_transition(incident, "recovered", "rule_deleted", now)
            if await repository.delete_rule(project.id, rule_id):
                AuditRepository(session).record(
                    user,
                    project.organization_id,
                    AuditEvent.ALERT_DELETED,
                    rule_id,
                    project_id=project.id,
                )

    async def list_incidents(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        status: IncidentStatus | None,
        rule_id: int | None,
        before: int | None,
        limit: int,
    ) -> list[IncidentOut]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, organization_ref, project_ref)
            incidents = await AlertRepository(session).incidents(
                project.id, status, rule_id, before, limit
            )
            return [IncidentOut.model_validate(incident) for incident in incidents]

    async def get_incident(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        incident_id: int,
    ) -> IncidentDetailOut:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, organization_ref, project_ref)
            result = await AlertRepository(session).incident_with_history(project.id, incident_id)
            if result is None:
                raise not_found()
            incident, history = result
            return IncidentDetailOut(
                **IncidentOut.model_validate(incident).model_dump(),
                transitions=[IncidentTransitionOut.model_validate(item) for item in history],
            )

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

    async def _send(
        self,
        stored_action: dict[str, Any],
        payload: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> None:
        action = self._secrets.decrypt_action(stored_action)
        if action["type"] == "telegram":
            async with self._database.session() as session:
                context = await AlertRepository(session).notification_context(
                    payload["project_id"], payload.get("issue_id")
                )
            payload = {**payload, **context}
        await channel(self._settings, action, self._http, idempotency_key=idempotency_key).send(
            payload
        )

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
                lock = f"delivery:{delivery_id}"
                await task.configure(lock=lock, queueing_lock=lock).defer_async(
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
        return await repository.cooling_down(
            rule.id, issue_id, datetime.now(UTC) - timedelta(seconds=rule.cooldown)
        )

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
            key = None
            if stored_action["type"] == "webhook" and record.rule_id is not None:
                # SQLite may reuse a delivery ID after retention deletes old rows.
                target = action_id(record.rule_id, record.action_index, stored_action)
                identity = f"erivo:delivery:{target}:{record.id}:{record.created_at.isoformat()}"
                key = str(uuid5(NAMESPACE_URL, identity))
            await self._send(stored_action, record.payload, idempotency_key=key)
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
        await self._check_incidents("metric")

    async def check_frequency(self) -> None:
        await self._check_incidents("event_frequency")

    async def _check_incidents(self, kind: str) -> None:
        async with self._database.session() as session:
            rules = await AlertRepository(session).evaluation_rules(kind)

        for rule_id, project_id in rules:
            async with self._database.transaction() as session:
                repository = AlertRepository(session)
                rule = await repository.lock_evaluation_rule(project_id, rule_id)
                if rule is not None and rule.is_active and rule.kind == kind:
                    await self._evaluate_rule(repository, rule)

    async def _evaluate_rule(self, repository: AlertRepository, rule: AlertRule) -> None:
        filters = EventFilters.parse(rule.filters)
        if filters is None or (rule.kind == "metric" and (filters.level or filters.tags)):
            return
        try:
            condition = IncidentCondition.model_validate(rule.filters.get("incident", {}))
        except ValidationError:
            # Old APIs accepted arbitrary JSON in filters.
            logger.warning("invalid_incident_condition", extra={"rule_id": rule.id})
            return

        now = datetime.now(UTC)
        window = timedelta(minutes=rule.window_minutes)
        since = now - window
        needs_previous = condition.comparison != "absolute"
        opened = await repository.open_incidents(rule.id)
        current = await repository.evaluation_values(rule, filters, since, now)
        previous: Mapping[int | None, float | None] = (
            await repository.evaluation_values(rule, filters, since - window, since)
            if needs_previous
            else {}
        )
        targets = set(current) | set(previous) | set(opened)
        valid_issues = await repository.active_issue_ids(
            rule.project_id, {item for item in targets if item is not None}
        )
        for issue_id in sorted(targets, key=lambda value: value or 0):
            incident = opened.get(issue_id)
            if issue_id is not None and issue_id not in valid_issues:
                if incident is not None:
                    repository.record_transition(incident, "recovered", "target_unavailable", now)
                    if condition.notify_recovery:
                        await repository.queue_incident_transition(rule, incident, "recovered", now)
                continue

            empty = 0 if rule.kind == "event_frequency" else None
            evaluation = incident_evaluation(
                condition,
                now,
                current.get(issue_id, empty),
                previous.get(issue_id, empty) if needs_previous else None,
            )
            await self._evaluate_target(
                repository, rule, condition, filters, issue_id, incident, evaluation
            )

    async def _evaluate_target(
        self,
        repository: AlertRepository,
        rule: AlertRule,
        condition: IncidentCondition,
        filters: EventFilters,
        issue_id: int | None,
        incident: AlertIncident | None,
        evaluation: IncidentEvaluation,
    ) -> None:
        transition = incident_transition(condition, rule.threshold, incident, evaluation)
        if incident is None and transition is None:
            return

        now = evaluation.at
        if rule.kind == "event_frequency" and evaluation.value:
            since = now - timedelta(minutes=rule.window_minutes)
            evaluation.users = await repository.frequency_users(rule, filters, since, now, issue_id)
        if incident is None:
            minutes = condition.escalation_minutes
            incident = await repository.open_incident(
                rule, issue_id, evaluation, now + timedelta(minutes=minutes) if minutes else None
            )
        else:
            incident.evaluation = evaluation.model_dump(mode="json")

        if transition is not None:
            reason = "no_data" if evaluation.no_data else "threshold"
            if transition == "escalated":
                reason = "timer"
            repository.record_transition(incident, transition, reason, now)
            if transition != "recovered" or condition.notify_recovery:
                await repository.queue_incident_transition(rule, incident, transition, now)


def incident_transition(
    condition: IncidentCondition,
    threshold: int,
    incident: AlertIncident | None,
    evaluation: IncidentEvaluation,
) -> TransitionType | None:
    compared = evaluation.compared_value
    high = condition.operator == "gte"
    if incident is None:
        if compared is None:
            triggered = condition.no_data == "open"
        else:
            triggered = compared >= threshold if high else compared <= threshold
        return "open" if triggered else None

    recovery = condition.recovery_threshold
    if compared is None:
        recovered = condition.no_data == "recover"
    elif recovery is None:
        recovered = compared < threshold if high else compared > threshold
    else:
        recovered = compared <= recovery if high else compared >= recovery
    if recovered:
        return "recovered"
    due = incident.escalation_due_at
    if (
        due is not None
        and (due.replace(tzinfo=UTC) if due.tzinfo is None else due) <= evaluation.at
    ):
        return "escalated"
    return None


def incident_evaluation(
    condition: IncidentCondition, now: datetime, value: float | None, previous: float | None
) -> IncidentEvaluation:
    compared = value
    if condition.comparison != "absolute":
        compared = None
        if value is not None and previous is not None:
            if condition.comparison == "difference":
                compared = value - previous
            elif previous != 0:
                compared = (value - previous) / abs(previous) * 100
    return IncidentEvaluation(
        at=now,
        value=value,
        previous_value=previous,
        compared_value=compared,
        no_data=compared is None,
    )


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
