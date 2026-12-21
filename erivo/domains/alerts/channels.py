import hashlib
import hmac
from email.message import EmailMessage
from html import escape
from typing import Any, Protocol
from urllib.parse import quote, unquote, urlsplit

import aiosmtplib
import httpx
import orjson

from erivo.core.settings import Settings
from erivo.domains.alerts.integration_clients import Jira, Linear, PagerDuty
from erivo.domains.alerts.network import ensure_public_url


class NotificationChannel(Protocol):
    async def send(self, payload: dict[str, Any]) -> None: ...


def uptime_heading(payload: dict[str, Any]) -> str:
    return "Uptime recovered" if payload.get("status") == "recovered" else "Uptime down"


def cron_heading(payload: dict[str, Any]) -> str:
    return "Cron recovered" if payload.get("status") == "recovered" else "Cron failed"


def monitor_heading(payload: dict[str, Any]) -> str | None:
    if payload.get("kind") == "uptime":
        return uptime_heading(payload)
    if payload.get("kind") == "cron":
        return cron_heading(payload)
    return None


def format_alert(payload: dict[str, Any]) -> str:
    if heading := monitor_heading(payload):
        project = payload.get("project_slug") or payload.get("project_id")
        return f"{heading}: {payload.get('title', '')} (project {project})"
    return (
        f"{payload.get('kind')}: {payload.get('title', '')} "
        f"(project {payload.get('project_id')}, issue {payload.get('issue_id')})"
    )


def format_telegram_alert(payload: dict[str, Any], public_url: str) -> dict[str, Any]:
    kind = str(payload.get("kind") or "")
    heading = monitor_heading(payload) or {
        "new_issue": "New issue",
        "regression": "Issue regressed",
        "event_frequency": "High error frequency",
        "metric": "Metric alert",
        "test": "Test notification",
    }.get(kind, "Erivo alert")
    project = payload.get("project_slug") or f"#{payload['project_id']}"
    issue_id = payload.get("issue_id")
    issue_number = payload.get("issue_number") or issue_id
    if issue_number is not None:
        heading = f"{heading} #{issue_number}"
    summary = [escape(project[:160])]
    if level := payload.get("level"):
        summary.append(escape(str(level)[:160].capitalize()))
    if (occurrences := payload.get("occurrences")) is not None:
        unit = "occurrence" if occurrences == 1 else "occurrences"
        summary.append(f"{occurrences} {unit}")
    lines = [f"<b>{heading}</b>", f"<i>{' · '.join(summary)}</i>"]

    lines.extend(_telegram_details(payload))

    message: dict[str, Any] = {
        "text": "\n".join(lines),
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }
    if button := telegram_button(payload, public_url):
        message["reply_markup"] = {"inline_keyboard": [[button]]}
    return message


def _telegram_details(payload: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    title = str(payload.get("title") or "").strip()
    if title:
        excerpt = escape(title[:700] + ("…" if len(title) > 700 else ""))
        lines.extend(["", f"<blockquote>{excerpt}</blockquote>"])
    details: list[str] = []
    if culprit := payload.get("culprit"):
        details.append(f"<code>{escape(str(culprit)[:160])}</code>")
    if release := payload.get("release"):
        details.append(f"Release <code>{escape(str(release)[:160])}</code>")
    if details:
        lines.extend(["", *details])
    return lines


def telegram_button(payload: dict[str, Any], public_url: str) -> dict[str, str] | None:
    org = payload.get("organization_slug")
    project = payload.get("project_slug")
    if not org or not project:
        return None

    base = urlsplit(public_url)
    if base.scheme == "http" and base.hostname == "localhost":
        # Telegram requires a dotted hostname or IP for button URLs.
        port = f":{base.port}" if base.port is not None else ""
        public_url = base._replace(netloc=f"127.0.0.1{port}").geturl()

    org_url = f"{public_url.rstrip('/')}/o/{quote(org, safe='')}"
    if (issue_id := payload.get("issue_id")) is not None:
        return {"text": "Open issue", "url": f"{org_url}/issues/{issue_id}"}
    project_url = f"{org_url}/p/{quote(project, safe='')}"
    if payload.get("kind") == "metric":
        return {"text": "Open project metrics", "url": f"{project_url}/metrics"}
    if payload.get("kind") == "uptime" and (slug := payload.get("monitor_slug")):
        return {
            "text": "Open uptime monitor",
            "url": f"{project_url}/uptime?monitor={quote(slug, safe='')}",
        }
    if payload.get("kind") == "cron" and (monitor_id := payload.get("monitor_id")) is not None:
        return {
            "text": "Open cron monitor",
            "url": f"{project_url}/cron?monitor={quote(str(monitor_id), safe='')}",
        }
    return {"text": "Open alert rules", "url": f"{project_url}/alerts"}


class Webhook:
    def __init__(
        self,
        client: httpx.AsyncClient,
        url: str,
        secret: str = "",
        allow_private: bool = False,
        *,
        idempotency_key: str | None = None,
    ) -> None:
        self._idempotency_key = idempotency_key
        self._client = client
        self._url = url
        self._secret = secret
        self._allow_private = allow_private

    async def send(self, payload: dict[str, Any]) -> None:
        await ensure_public_url(self._url, allow_private=self._allow_private)
        data = orjson.dumps(payload)
        signature = hmac.new(
            self._secret.encode(),
            data,
            hashlib.sha256,
        ).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "X-Erivo-Signature": f"sha256={signature}",
        }
        if self._idempotency_key:
            headers["Idempotency-Key"] = self._idempotency_key
        response = await self._client.post(self._url, content=data, headers=headers)
        response.raise_for_status()


class Slack(Webhook):
    async def send(self, payload: dict[str, Any]) -> None:
        await super().send({"text": format_alert(payload)})


class Telegram(Webhook):
    def __init__(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        public_url: str,
        allow_private: bool = False,
    ) -> None:
        super().__init__(
            client,
            f"https://api.telegram.org/bot{token}/sendMessage",
            allow_private=allow_private,
        )
        self._chat_id = chat_id
        self._public_url = public_url

    async def send(self, payload: dict[str, Any]) -> None:
        await super().send(
            {
                "chat_id": self._chat_id,
                **format_telegram_alert(payload, self._public_url),
            }
        )


class Email:
    def __init__(self, url: str, to: str, sender: str) -> None:
        self._url = url
        self._to = to
        self._sender = sender

    async def send(self, payload: dict[str, Any]) -> None:
        parsed = urlsplit(self._url)
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = self._to
        kind = payload.get("kind", "alert")
        subject = monitor_heading(payload) or kind
        message["Subject"] = f"Erivo: {subject}"
        message.set_content(format_alert(payload))
        await aiosmtplib.send(
            message,
            hostname=parsed.hostname,
            port=parsed.port or (465 if parsed.scheme == "smtps" else 587),
            username=unquote(parsed.username) if parsed.username else None,
            password=unquote(parsed.password) if parsed.password else None,
            use_tls=parsed.scheme == "smtps",
            timeout=15,
        )


def channel(
    settings: Settings,
    action: dict[str, Any],
    client: httpx.AsyncClient,
    *,
    idempotency_key: str | None = None,
) -> NotificationChannel:
    kind = action["type"]
    if kind == "webhook":
        return Webhook(
            client,
            action["url"],
            action.get("secret", ""),
            settings.ALLOW_PRIVATE_WEBHOOKS,
            idempotency_key=idempotency_key,
        )
    if kind == "slack":
        return Slack(
            client,
            action["url"],
            allow_private=settings.ALLOW_PRIVATE_WEBHOOKS,
        )
    if kind == "telegram":
        return Telegram(
            client,
            action["token"],
            action["chat_id"],
            settings.PUBLIC_URL,
            settings.ALLOW_PRIVATE_WEBHOOKS,
        )
    if kind == "email":
        return Email(
            settings.EMAIL_URL,
            action["to"],
            action.get("from", "erivo@localhost"),
        )
    if kind == "jira":
        return Jira(client, action, settings.PUBLIC_URL)
    if kind == "linear":
        return Linear(client, action, settings.PUBLIC_URL)
    if kind == "pagerduty":
        return PagerDuty(client, action["token"], settings.PUBLIC_URL)
    raise ValueError("unknown notification channel")
