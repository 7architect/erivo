import re
from hashlib import sha256
from typing import Any, cast
from uuid import uuid4

import httpx

JIRA_SITE = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
JIRA_PROJECT_KEY = r"[A-Z][A-Z0-9]{1,49}"
JIRA_NUMERIC_ID = r"[1-9][0-9]{0,19}"


class IntegrationDeliveryError(ValueError):
    """Provider failure safe to log; never includes request or response content."""


async def request(
    client: httpx.AsyncClient, method: str, url: str, **kwargs: Any
) -> httpx.Response:
    # All origins and paths are fixed or validated by the individual clients.
    # Do not forward credentials to a provider-controlled redirect target.
    try:
        response = await client.request(method, url, follow_redirects=False, **kwargs)
    except (httpx.HTTPError, ValueError):
        raise IntegrationDeliveryError("Integration request failed") from None
    if not response.is_success:
        raise IntegrationDeliveryError(f"Integration returned HTTP {response.status_code}")
    return response


def response_object(response: httpx.Response) -> dict[str, Any]:
    try:
        value = response.json()
    except ValueError:
        raise IntegrationDeliveryError("Invalid integration response") from None
    if not isinstance(value, dict):
        raise IntegrationDeliveryError("Invalid integration response")
    return cast(dict[str, Any], value)


def alert_keys(public_url: str, payload: dict[str, Any]) -> tuple[str, str, bool]:
    """Return correlation key, trigger receipt and whether the correlation never recurs."""
    project = payload["project_id"]
    kind = payload["kind"]
    event_id = payload.get("id")
    if event_id is None:
        event_id = uuid4()
    incident_id = payload.get("incident_id")
    if incident_id is not None:
        scope = f"incident:{incident_id}"
    elif kind == "test":
        scope = f"test:{event_id}"
    elif kind in {"uptime", "cron"}:
        monitor = payload.get("monitor_id") or payload.get("monitor_slug")
        scope = f"{kind}:{monitor}"
    elif (issue_id := payload.get("issue_id")) is not None:
        scope = f"issue:{issue_id}"
    else:
        scope = f"alert:{kind}:{payload.get('rule_id') or event_id}"

    def digest(value: str) -> str:
        return sha256(f"{public_url.rstrip('/')}:{project}:{value}".encode()).hexdigest()

    return f"erivo-{digest(scope)}", f"erivo-event-{digest(str(event_id))}", incident_id is not None


def recovered(payload: dict[str, Any]) -> bool:
    return payload.get("status") == "recovered"


def summary(payload: dict[str, Any], limit: int) -> str:
    text = " ".join(str(payload.get("title") or "").split())
    return (text or f"Erivo {payload['kind']} alert")[:limit]


class Jira:
    def __init__(self, client: httpx.AsyncClient, action: dict[str, Any], public_url: str) -> None:
        self._client = client
        site = action["jira_site"]
        self._project_key = action["jira_project_key"]
        if not re.fullmatch(JIRA_SITE, site) or not re.fullmatch(
            JIRA_PROJECT_KEY, self._project_key
        ):
            raise IntegrationDeliveryError("Invalid Jira Cloud site or project key")
        self._url = f"https://{site}.atlassian.net/rest/api/3"
        self._auth = httpx.BasicAuth(action["jira_email"], action["token"])
        self._issue_type = action["jira_issue_type_id"]
        self._transition = action["jira_recovery_transition_id"]
        self._public_url = public_url

    async def send(self, payload: dict[str, Any]) -> None:
        key, receipt, single_incident = alert_keys(self._public_url, payload)
        is_recovery = recovered(payload)
        jql = f'project = "{self._project_key}" AND labels = "{key}"'
        if is_recovery:
            jql += " AND statusCategory != Done"
        elif not single_incident:
            jql += f' AND (statusCategory != Done OR labels = "{receipt}")'
        response = await request(
            self._client,
            "POST",
            f"{self._url}/search/jql",
            auth=self._auth,
            json={"jql": f"{jql} ORDER BY created DESC", "fields": ["id"], "maxResults": 1},
        )
        issues: Any = response_object(response).get("issues")
        if not isinstance(issues, list):
            raise IntegrationDeliveryError("Invalid Jira search response")
        if issues:
            if is_recovery:
                first: Any = cast(list[Any], issues)[0]
                issue_id: Any = (
                    cast(dict[str, Any], first).get("id") if isinstance(first, dict) else None
                )
                if not isinstance(issue_id, str) or not re.fullmatch(JIRA_NUMERIC_ID, issue_id):
                    raise IntegrationDeliveryError("Invalid Jira issue ID")
                response = await request(
                    self._client,
                    "POST",
                    f"{self._url}/issue/{issue_id}/transitions",
                    auth=self._auth,
                    json={"transition": {"id": self._transition}},
                )
                if response.status_code != 204:
                    raise IntegrationDeliveryError("Jira did not transition the issue")
            return
        if not is_recovery:
            response = await request(
                self._client,
                "POST",
                f"{self._url}/issue",
                auth=self._auth,
                json={
                    "fields": {
                        "project": {"key": self._project_key},
                        "issuetype": {"id": self._issue_type},
                        "summary": summary(payload, 255),
                        "labels": [key, receipt],
                    }
                },
            )
            if response.status_code != 201:
                raise IntegrationDeliveryError("Jira did not create an issue")


_LINEAR_FIND_ISSUE = """
query ErivoFindIssue($team: String!, $filter: IssueFilter!) {
  team(id: $team) { issues(first: 1, filter: $filter) { nodes { id } } }
}
"""
_LINEAR_CREATE_ISSUE = """
mutation ErivoCreateIssue($input: IssueCreateInput!) {
  issueCreate(input: $input) { success }
}
"""
_LINEAR_RECOVER_ISSUE = """
mutation ErivoRecoverIssue($id: String!, $input: IssueUpdateInput!) {
  issueUpdate(id: $id, input: $input) { success }
}
"""


class Linear:
    def __init__(self, client: httpx.AsyncClient, action: dict[str, Any], public_url: str) -> None:
        self._client = client
        self._token = action["token"]
        self._team = action["linear_team_id"]
        self._state = action["linear_recovery_state_id"]
        self._public_url = public_url

    async def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        response = await request(
            self._client,
            "POST",
            "https://api.linear.app/graphql",
            headers={"Authorization": self._token},
            json={"query": query, "variables": variables},
        )
        body = response_object(response)
        data = body.get("data")
        if body.get("errors") or not isinstance(data, dict):
            raise IntegrationDeliveryError("Linear rejected the operation")
        return cast(dict[str, Any], data)

    async def send(self, payload: dict[str, Any]) -> None:
        key, receipt, single_incident = alert_keys(self._public_url, payload)
        is_recovery = recovered(payload)
        open_state = {"state": {"type": {"nin": ["completed", "canceled"]}}}
        filters: dict[str, Any] = {"description": {"contains": key}}
        if is_recovery:
            filters.update(open_state)
        elif not single_incident:
            filters["or"] = [open_state, {"description": {"contains": receipt}}]
        data = await self._graphql(_LINEAR_FIND_ISSUE, {"team": self._team, "filter": filters})
        try:
            nodes = data["team"]["issues"]["nodes"]
        except (KeyError, TypeError):
            raise IntegrationDeliveryError("Invalid Linear team or issue search") from None
        if not isinstance(nodes, list):
            raise IntegrationDeliveryError("Invalid Linear search response")
        if nodes and is_recovery:
            first: Any = cast(list[Any], nodes)[0]
            issue_id: Any = (
                cast(dict[str, Any], first).get("id") if isinstance(first, dict) else None
            )
            if not isinstance(issue_id, str) or not issue_id:
                raise IntegrationDeliveryError("Invalid Linear issue ID")
            data = await self._graphql(
                _LINEAR_RECOVER_ISSUE, {"id": issue_id, "input": {"stateId": self._state}}
            )
            self._require_success(data.get("issueUpdate"))
        elif not nodes and not is_recovery:
            data = await self._graphql(
                _LINEAR_CREATE_ISSUE,
                {
                    "input": {
                        "teamId": self._team,
                        "title": summary(payload, 255),
                        "description": f"Erivo correlation: `{key}`\n\nErivo event: `{receipt}`",
                    }
                },
            )
            self._require_success(data.get("issueCreate"))

    @staticmethod
    def _require_success(value: Any) -> None:
        if not isinstance(value, dict) or cast(dict[str, Any], value).get("success") is not True:
            raise IntegrationDeliveryError("Linear rejected the issue change")


class PagerDuty:
    def __init__(self, client: httpx.AsyncClient, token: str, public_url: str) -> None:
        self._client = client
        self._token = token
        self._public_url = public_url

    async def send(self, payload: dict[str, Any]) -> None:
        key, _, _ = alert_keys(self._public_url, payload)
        is_recovery = recovered(payload)
        body: dict[str, Any] = {
            "routing_key": self._token,
            "dedup_key": key,
            "event_action": "resolve" if is_recovery else "trigger",
        }
        if not is_recovery:
            body["payload"] = {
                "summary": summary(payload, 1024),
                "source": f"Erivo project {payload['project_id']}",
                "severity": {
                    "fatal": "critical",
                    "warning": "warning",
                    "info": "info",
                    "debug": "info",
                }.get(str(payload.get("level")), "error"),
            }
        response = await request(
            self._client, "POST", "https://events.pagerduty.com/v2/enqueue", json=body
        )
        if response.status_code != 202 or response_object(response).get("status") != "success":
            raise IntegrationDeliveryError("PagerDuty did not accept the event")
