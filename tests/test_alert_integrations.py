import json
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from erivo.core.crypto import SecretBox
from erivo.core.settings import Settings
from erivo.domains.alerts.channels import channel
from erivo.domains.alerts.integration_clients import IntegrationDeliveryError
from erivo.domains.alerts.models import AlertRule
from erivo.domains.alerts.schemas import Action, RuleIn, RuleOut
from erivo.domains.alerts.service import rule_values

JIRA = {
    "type": "jira",
    "jira_site": "acme-support",
    "jira_email": "alerts@acme.example",
    "jira_project_key": "OPS",
    "jira_issue_type_id": "10002",
    "jira_recovery_transition_id": "31",
    "token": "jira-private-token",
}
LINEAR = {
    "type": "linear",
    "linear_team_id": str(uuid4()),
    "linear_recovery_state_id": str(uuid4()),
    "token": "lin_api_private",
}
PAGERDUTY = {"type": "pagerduty", "token": "pd-private-token"}
SETTINGS = Settings(PUBLIC_URL="https://erivo.example", ALLOW_PRIVATE_WEBHOOKS=True)
INCIDENT = {
    "kind": "metric",
    "project_id": 7,
    "incident_id": 5,
    "id": 81,
    "status": "open",
    "title": "High error rate",
    "level": "fatal",
}


async def test_jira_creates_once_and_transitions_the_matching_incident() -> None:
    labels: list[str] = []
    calls: list[str] = []
    is_done = False

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal is_done
        path = request.url.path.removeprefix("/rest/api/3")
        calls.append(path)
        assert request.url.host == "acme-support.atlassian.net"
        assert request.headers["Authorization"] == (
            "Basic YWxlcnRzQGFjbWUuZXhhbXBsZTpqaXJhLXByaXZhdGUtdG9rZW4="
        )
        body = json.loads(request.content)
        if path == "/search/jql":
            jql = body["jql"]
            assert 'project = "OPS"' in jql
            found = labels and f'labels = "{labels[0]}"' in jql
            found = found and (not is_done or "statusCategory != Done" not in jql)
            return httpx.Response(200, json={"issues": [{"id": "10489"}] if found else []})
        if path == "/issue":
            fields = body["fields"]
            assert fields["project"] == {"key": "OPS"}
            assert fields["issuetype"] == {"id": "10002"}
            assert fields["summary"] == "High error rate"
            labels.extend(fields["labels"])
            return httpx.Response(201, json={"id": "10489"})
        assert path == "/issue/10489/transitions"
        assert body == {"transition": {"id": "31"}}
        is_done = True
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        jira = channel(SETTINGS, JIRA, client)
        await jira.send(INCIDENT)
        await jira.send({**INCIDENT, "id": 82, "status": "escalated"})
        await jira.send({**INCIDENT, "id": 83, "status": "recovered"})
        await jira.send({**INCIDENT, "id": 83, "status": "recovered"})
        await jira.send(INCIDENT)
    assert calls.count("/issue") == 1
    assert calls.count("/issue/10489/transitions") == 1
    assert is_done


async def test_linear_creates_and_completes_an_uptime_ticket() -> None:
    marker = None
    calls: list[str] = []
    issue_id = str(uuid4())

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal marker
        assert request.url == "https://api.linear.app/graphql"
        assert request.headers["Authorization"] == LINEAR["token"]
        body = json.loads(request.content)
        variables = body["variables"]
        if "ErivoFindIssue" in body["query"]:
            assert variables["team"] == LINEAR["linear_team_id"]
            key = variables["filter"]["description"]["contains"]
            if marker is not None:
                assert key == marker
            assert "or" in variables["filter"] if not calls else "state" in variables["filter"]
            nodes = [{"id": issue_id}] if marker else []
            return httpx.Response(200, json={"data": {"team": {"issues": {"nodes": nodes}}}})
        if "ErivoCreateIssue" in body["query"]:
            calls.append("create")
            assert variables["input"]["teamId"] == LINEAR["linear_team_id"]
            marker = variables["input"]["description"].split("`")[1]
            return httpx.Response(200, json={"data": {"issueCreate": {"success": True}}})
        calls.append("recover")
        assert variables == {
            "id": issue_id,
            "input": {"stateId": LINEAR["linear_recovery_state_id"]},
        }
        return httpx.Response(200, json={"data": {"issueUpdate": {"success": True}}})

    payload = {"kind": "uptime", "project_id": 2, "monitor_id": 8, "id": 1, "status": "down"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        linear = channel(SETTINGS, LINEAR, client)
        await linear.send(payload)
        await linear.send({**payload, "id": 2, "status": "recovered"})
    assert calls == ["create", "recover"]


async def test_pagerduty_correlates_triggers_and_recovery() -> None:
    calls: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://events.pagerduty.com/v2/enqueue"
        calls.append(json.loads(request.content))
        return httpx.Response(202, json={"status": "success"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        pagerduty = channel(SETTINGS, PAGERDUTY, client)
        await pagerduty.send(INCIDENT)
        await pagerduty.send({**INCIDENT, "id": 82, "status": "recovered"})
        await pagerduty.send({**INCIDENT, "incident_id": 6, "id": 83})
        await pagerduty.send({"kind": "test", "project_id": 7})
        await pagerduty.send({"kind": "test", "project_id": 7})

    trigger, recovery, other, test_one, test_two = calls
    assert trigger["payload"]["severity"] == "critical"
    assert recovery == {
        "routing_key": PAGERDUTY["token"],
        "event_action": "resolve",
        "dedup_key": trigger["dedup_key"],
    }
    assert len({call["dedup_key"] for call in (trigger, other, test_one, test_two)}) == 4


@pytest.mark.parametrize("action", [JIRA, LINEAR, PAGERDUTY])
def test_channel_token_encrypted_redacted_and_preserved_on_update(action: dict) -> None:
    secret_box = SecretBox("test-secret")
    initial = RuleIn(name="Operations", kind="new_issue", actions=[Action.model_validate(action)])
    values = rule_values(initial, secret_box)
    ciphertext = values["actions"][0]["token"]
    assert ciphertext != action["token"]
    assert secret_box.decrypt(ciphertext) == action["token"]
    current = AlertRule(id=10, project_id=3, **values)
    public = RuleOut.model_validate(current).redacted().actions[0]
    assert public.pop("configured") == ["token"]
    assert "token" not in public
    update = initial.model_copy(update={"actions": [Action.model_validate(public)]})
    assert rule_values(update, secret_box, current)["actions"][0]["token"] == ciphertext


@pytest.mark.parametrize(
    "action",
    [
        {**JIRA, "jira_site": "acme.atlassian.net@127.0.0.1"},
        {**JIRA, "jira_project_key": 'OPS" OR project != "OPS'},
        {**JIRA, "url": "http://127.0.0.1"},
        {**LINEAR, "linear_team_id": "not-a-uuid"},
        {**PAGERDUTY, "token": "enc:plaintext"},
        {**PAGERDUTY, "token": "invalid\r\nAuthorization: other"},
        {"type": "pagerduty"},
    ],
)
def test_invalid_integration_configuration(action: dict) -> None:
    with pytest.raises(ValidationError):
        Action.model_validate(action)


async def test_provider_redirect_not_followed_even_when_shared_client_follows_redirects() -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(307, headers={"Location": "http://127.0.0.1/"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as client:
        with pytest.raises(IntegrationDeliveryError, match="HTTP 307"):
            await channel(SETTINGS, JIRA, client).send(INCIDENT)
    assert calls == ["acme-support.atlassian.net"]


async def test_linear_graphql_failure_does_not_log_provider_error_or_create_ticket() -> None:
    secret = LINEAR["token"]
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content)["query"])
        return httpx.Response(200, json={"errors": [{"message": f"Rejected {secret}"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(IntegrationDeliveryError) as failure:
            await channel(SETTINGS, LINEAR, client).send(INCIDENT)
    assert secret not in str(failure.value)
    assert len(calls) == 1 and "ErivoFindIssue" in calls[0]


async def test_issue_regression_shares_pagerduty_key_with_new_issue() -> None:
    keys: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        keys.append(json.loads(request.content)["dedup_key"])
        return httpx.Response(202, json={"status": "success"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        pagerduty = channel(SETTINGS, PAGERDUTY, client)
        issue = {"kind": "new_issue", "project_id": 7, "issue_id": 5, "id": 80}
        await pagerduty.send(issue)
        await pagerduty.send({**issue, "kind": "regression", "id": 81})
        await pagerduty.send({**issue, "project_id": 8})
    assert keys[0] == keys[1] != keys[2]


async def test_jira_does_not_follow_issue_id_from_provider_as_path() -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"issues": [{"id": "../../other?secret=true"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(IntegrationDeliveryError, match="Invalid Jira issue ID"):
            await channel(SETTINGS, JIRA, client).send({**INCIDENT, "status": "recovered"})
    assert calls == ["/rest/api/3/search/jql"]
