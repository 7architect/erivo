from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from erivo.mcp.config import McpConfig
from erivo.mcp.server import build_server
from erivo.mcp.tools import McpTools


class FakeClient:
    def __init__(self, base_url: str, token: str, responses: dict[str, Any]) -> None:
        self.base_url = base_url
        self.token = token
        self.responses = responses
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self.calls.append(("GET", path, params))
        return self.responses.get(path, [])

    async def put(self, path: str, body: dict[str, Any]) -> Any:
        self.calls.append(("PUT", path, body))
        return {"id": "1", "status": body.get("status", "unresolved")}

    async def post(self, path: str, body: dict[str, Any]) -> Any:
        self.calls.append(("POST", path, body))
        return {"id": 1, "body": body["body"]}

    async def __aenter__(self) -> "FakeClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class FakeContext:
    def __init__(self, headers: dict[str, str] | None = None) -> None:
        self.headers = headers or {}


def config(**overrides: Any) -> McpConfig:
    values = {
        "base_url": "http://erivo",
        "token": "env-token",
        "org": None,
        "project": None,
        "enable_writes": False,
        "transport": "stdio",
        "host": "127.0.0.1",
        "port": 8001,
    }
    values.update(overrides)
    return McpConfig(**values)


def install(monkeypatch: pytest.MonkeyPatch, responses: dict[str, Any]) -> list[FakeClient]:
    created: list[FakeClient] = []

    def factory(base_url: str, token: str) -> FakeClient:
        client = FakeClient(base_url, token, responses)
        created.append(client)
        return client

    monkeypatch.setattr("erivo.mcp.tools.ErivoClient", factory)
    return created


async def test_list_projects_uses_org_and_token(monkeypatch: pytest.MonkeyPatch) -> None:
    clients = install(monkeypatch, {"/api/0/organizations/demo/projects/": [{"slug": "web"}]})
    tools = McpTools(config())

    result = await tools.list_projects(FakeContext(), org="demo")  # type: ignore[arg-type]

    assert result == [{"slug": "web"}]
    assert clients[0].token == "env-token"
    assert clients[0].calls[0][1] == "/api/0/organizations/demo/projects/"


async def test_authorization_header_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    clients = install(monkeypatch, {"/api/0/organizations/": []})
    tools = McpTools(config())

    await tools.list_organizations(
        FakeContext({"authorization": "Bearer request-token"})  # type: ignore[arg-type]
    )

    assert clients[0].token == "request-token"


async def test_org_scope_is_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, {})
    tools = McpTools(config(org="demo"))

    with pytest.raises(ToolError):
        await tools.list_projects(FakeContext(), org="other")  # type: ignore[arg-type]


async def test_update_requires_a_field(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, {})
    tools = McpTools(config())

    with pytest.raises(ToolError):
        await tools.update_issue(FakeContext(), issue_id=1)  # type: ignore[arg-type]


async def test_update_issue_maps_snake_case(monkeypatch: pytest.MonkeyPatch) -> None:
    clients = install(monkeypatch, {})
    tools = McpTools(config())

    result = await tools.update_issue(
        FakeContext(),  # type: ignore[arg-type]
        issue_id=7,
        org="demo",
        status="resolved",
        assigned_to="user:3",
    )

    assert result["status"] == "resolved"
    assert clients[0].calls[0][2] == {"status": "resolved", "assignedTo": "user:3"}


async def test_write_tools_are_absent_by_default() -> None:
    server = build_server(config())
    names = [tool.name for tool in await server.list_tools()]

    assert "update_issue" not in names
    assert "add_comment" not in names


async def test_write_tools_are_present_when_enabled() -> None:
    server = build_server(config(enable_writes=True))
    names = [tool.name for tool in await server.list_tools()]

    assert "update_issue" in names
    assert "add_comment" in names


@pytest.mark.parametrize(
    ("name", "params"),
    [
        ("get_issue", {}),
        ("get_issue_context", {}),
        ("get_latest_investigation", {}),
        ("get_issue_stats", {}),
        ("list_issue_events", {}),
        ("get_event", {"event_id": "latest"}),
        ("update_issue", {"status": "resolved"}),
        ("add_comment", {"body": "note"}),
        ("merge_issues", {"sources": [8]}),
    ],
)
async def test_project_scope_precedes_issue_reads_and_writes(monkeypatch, name, params):
    path = "/api/0/organizations/demo/issues/7/"
    clients = install(monkeypatch, {path: {"project": {"slug": "other", "id": "3"}}})
    tools = McpTools(config(org="demo", project="web", enable_writes=True))
    with pytest.raises(ToolError, match="project"):
        await getattr(tools, name)(FakeContext(), 7, **params)
    assert clients[0].calls == [("GET", path, None)]


async def test_scoped_context_keeps_one_project_and_compacts_large_events(monkeypatch):
    import orjson

    from erivo.mcp.shaping import MAX_TOOL_BYTES

    path = "/api/0/organizations/demo/issues/7/"
    web = {"slug": "web", "id": "1"}
    other = {"slug": "private", "id": "2"}
    clients = install(
        monkeypatch,
        {
            "/api/0/organizations/demo/projects/": [other, web],
            path: {"project": web, "lastRelease": "v1"},
            path + "events/": [{"eventID": "a" * 32, "title": "界" * 100_000}],
            path + "events/" + "a" * 32 + "/": {"message": "界" * 100_000},
            "/api/0/organizations/demo/releases/v1/": {"version": "v1", "projects": [web, other]},
        },
    )
    tools = McpTools(config(org="demo", project="web"))
    assert await tools.list_projects(FakeContext()) == [web]
    result = await tools.get_issue_context(FakeContext(), 7)
    assert len(orjson.dumps(result)) <= MAX_TOOL_BYTES
    assert result["truncated"] and result["release"]["projects"] == [web]
    assert result["issue"]["project"] == web
    assert ("GET", "/api/0/organizations/demo/releases/v1/", {"project": "web"}) in clients[
        -1
    ].calls


async def test_read_latest_investigation_does_not_trigger_a_run(monkeypatch):
    path = "/api/0/organizations/demo/issues/7/investigations/"
    run = {"status": "completed", "report": {"recommendations": ["compare_releases"]}}
    clients = install(monkeypatch, {path: [run]})
    tools = McpTools(config(org="demo"))
    assert await tools.get_latest_investigation(FakeContext(), 7) == run
    assert clients[0].calls == [("GET", path, {"limit": 1})]
    assert await tools.get_latest_investigation(FakeContext(), 8) is None
    assert "get_latest_investigation" in [t.name for t in await build_server(config()).list_tools()]


async def test_monitor_and_release_lists_respect_mcp_project(monkeypatch):
    org = "/api/0/organizations/demo/"
    web, other = {"slug": "web"}, {"slug": "other"}
    clients = install(
        monkeypatch, {org + "releases/": [{"projects": [web, other]}, {"projects": [other]}]}
    )
    tools = McpTools(config(org="demo", project="web"))
    assert await tools.list_releases(FakeContext()) == [{"projects": [web]}]
    await tools.list_monitors(FakeContext())
    assert clients[-1].calls == [("GET", org + "monitors/", {"project": "web"})]
    await tools.get_monitor_checks(FakeContext(), "job")
    assert clients[-1].calls == [
        ("GET", org + "monitors/job/checks/", {"project": "web", "limit": 50})
    ]
