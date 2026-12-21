import asyncio
from typing import Any
from urllib.parse import quote

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from erivo.mcp.client import ErivoApiError, ErivoClient
from erivo.mcp.config import McpConfig
from erivo.mcp.shaping import compact_event, compact_transaction, compact_user_report, fit

READ = ToolAnnotations(read_only_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False)


class McpTools:
    def __init__(self, config: McpConfig) -> None:
        self._config = config

    def _token(self, ctx: Context) -> str:
        try:
            headers = ctx.headers or {}
        except ValueError:
            headers = {}
        value = headers.get("authorization") or headers.get("Authorization")
        if value and value.lower().startswith("bearer "):
            return value[7:].strip()
        if self._config.token:
            return self._config.token
        raise ToolError("ERIVO_TOKEN or Authorization: Bearer <token> is required")

    def _client(self, ctx: Context) -> ErivoClient:
        return ErivoClient(self._config.base_url, self._token(ctx))

    @staticmethod
    def _segment(value: str) -> str:
        if not value or value in (".", "..") or "/" in value or "\\" in value:
            raise ToolError("Invalid API path component")
        return quote(value, safe="")

    def _org(self, org: str | None) -> str:
        value = org or self._config.org
        if not value:
            raise ToolError("organization is required; pass org or set MCP_ORG")
        if self._config.org and value != self._config.org:
            raise ToolError(f"MCP is scoped to organization {self._config.org}")
        return self._segment(value)

    def _project(self, project: str | None) -> str:
        value = project or self._config.project
        if not value:
            raise ToolError("project is required; pass project or set MCP_PROJECT")
        if self._config.project and value != self._config.project:
            raise ToolError(f"MCP is scoped to project {self._config.project}")
        return self._segment(value)

    def _optional_project(self, project: str | None) -> str | None:
        if self._config.project:
            if project and project != self._config.project:
                raise ToolError(f"MCP is scoped to project {self._config.project}")
            return self._config.project
        return project

    def _project_params(self) -> dict[str, str]:
        return {"project": self._config.project} if self._config.project else {}

    def _matches_project(self, project: dict[str, Any]) -> bool:
        scope = self._config.project
        if not scope:
            return True
        if scope.isdecimal():
            return str(project.get("id")) == scope
        return project.get("slug") == scope

    async def _issue(self, client: ErivoClient, org: str, issue_id: int) -> dict[str, Any]:
        issue = await client.get(f"/api/0/organizations/{org}/issues/{issue_id}/")
        if self._config.project and not self._matches_project(issue["project"]):
            raise ToolError("Issue outside configured project")
        return issue

    def _release(self, release: dict[str, Any]) -> dict[str, Any]:
        if not self._config.project:
            return release
        projects = [p for p in release["projects"] if self._matches_project(p)]
        if not projects:
            raise ToolError("Release outside configured project")
        return {**release, "projects": projects}

    async def _get_release(self, client: ErivoClient, org: str, version: str) -> dict[str, Any]:
        if version in ("", ".", ".."):
            raise ErivoApiError("Invalid release version")
        release = await client.get(
            f"/api/0/organizations/{org}/releases/{quote(version, safe='')}/",
            params=self._project_params(),
        )
        return self._release(release)

    async def list_organizations(self, ctx: Context) -> list[dict[str, Any]]:
        """List organizations available to the current token."""
        async with self._client(ctx) as client:
            rows = await client.get("/api/0/organizations/")
        if self._config.org:
            rows = [row for row in rows if row.get("slug") == self._config.org]
        return rows

    async def list_projects(
        self,
        ctx: Context,
        org: str | None = None,
    ) -> list[dict[str, Any]]:
        """List projects in an organization."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            rows = await client.get(f"/api/0/organizations/{organization}/projects/")
        return [row for row in rows if self._matches_project(row)]

    async def list_members(
        self,
        ctx: Context,
        org: str | None = None,
    ) -> list[dict[str, Any]]:
        """List organization members with their IDs, emails and roles."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            return await client.get(f"/api/0/organizations/{organization}/members/")

    async def search_issues(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        query: str = "is:unresolved",
        stats_period: str | None = None,
        sort: str = "date",
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Search issues. query uses Erivo/Sentry syntax, sort is date|new|freq|user."""
        organization = self._org(org)
        selected_project = self._optional_project(project)
        params: dict[str, Any] = {
            "query": query,
            "sort": sort,
            "limit": max(1, min(limit, 100)),
        }
        if stats_period:
            params["statsPeriod"] = stats_period
        if selected_project:
            params["project"] = [selected_project]
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/organizations/{organization}/issues/",
                params=params,
            )

    async def get_issue(
        self,
        ctx: Context,
        issue_id: int,
        org: str | None = None,
    ) -> dict[str, Any]:
        """Get one issue by numeric ID."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            return await self._issue(client, organization, issue_id)

    async def get_issue_context(
        self,
        ctx: Context,
        issue_id: int,
        org: str | None = None,
        events_limit: int = 5,
        include_user_reports: bool = True,
    ) -> dict[str, Any]:
        """Build compact context for investigating an issue: details, tags, stats and events."""
        organization = self._org(org)
        issue_path = f"/api/0/organizations/{organization}/issues/{issue_id}/"
        events_path = f"/api/0/organizations/{organization}/issues/{issue_id}/events/"
        async with self._client(ctx) as client:
            issue = await self._issue(client, organization, issue_id)
            tags, stats, events = await asyncio.gather(
                client.get(f"{issue_path}tags/"),
                client.get(f"/api/0/issues/{issue_id}/stats/"),
                client.get(
                    events_path,
                    params={"limit": max(1, min(events_limit, 20))},
                ),
            )
            reports: list[dict[str, Any]] = []
            if include_user_reports:
                try:
                    raw_reports = await client.get(
                        f"/api/0/organizations/{organization}/issues/{issue_id}/user-reports/",
                        params={"limit": 10},
                    )
                    reports = [compact_user_report(row) for row in raw_reports]
                except ErivoApiError:
                    reports = []

            latest_event = None
            if events:
                event_id = events[0].get("eventID") or events[0].get("id")
                if event_id:
                    try:
                        ref = self._segment(str(event_id))
                        raw_event = await client.get(f"{events_path}{ref}/")
                        latest_event = compact_event(raw_event)
                    except ErivoApiError:
                        latest_event = None

            release = None
            version = issue.get("lastRelease") or issue.get("firstRelease")
            if version:
                try:
                    release = await self._get_release(client, organization, str(version))
                except ErivoApiError:
                    release = None

        return fit(
            {
                "issue": issue,
                "tags": tags,
                "stats": stats,
                "recent_events": events,
                "latest_event": latest_event,
                "user_reports": reports,
                "release": release,
            }
        )

    async def get_latest_investigation(
        self, ctx: Context, issue_id: int, org: str | None = None
    ) -> dict[str, Any] | None:
        """Read the latest stored investigation without triggering a new run."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            if self._config.project:
                await self._issue(client, organization, issue_id)
            rows = await client.get(
                f"/api/0/organizations/{organization}/issues/{issue_id}/investigations/",
                params={"limit": 1},
            )
        return fit(rows[0]) if rows else None

    async def list_issue_events(
        self,
        ctx: Context,
        issue_id: int,
        org: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List recent events for an issue."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            if self._config.project:
                await self._issue(client, organization, issue_id)
            return await client.get(
                f"/api/0/organizations/{organization}/issues/{issue_id}/events/",
                params={"limit": max(1, min(limit, 100))},
            )

    async def get_event(
        self,
        ctx: Context,
        issue_id: int,
        event_id: str,
        org: str | None = None,
        include_breadcrumbs: bool = True,
    ) -> dict[str, Any]:
        """Get a compact event with exception, stack frames and breadcrumbs."""
        organization = self._org(org)
        ref = self._segment(event_id)
        async with self._client(ctx) as client:
            if self._config.project:
                await self._issue(client, organization, issue_id)
            raw = await client.get(
                f"/api/0/organizations/{organization}/issues/{issue_id}/events/{ref}/"
            )
        event = compact_event(raw)
        if not include_breadcrumbs:
            event.pop("breadcrumbs", None)
        return event

    async def get_issue_stats(
        self,
        ctx: Context,
        issue_id: int,
        org: str | None = None,
    ) -> Any:
        """Get hourly issue counts."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            await self._issue(client, organization, issue_id)
            return await client.get(f"/api/0/issues/{issue_id}/stats/")

    async def list_transactions(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List recent transactions for a project."""
        organization = self._org(org)
        selected_project = self._project(project)
        async with self._client(ctx) as client:
            rows = await client.get(
                f"/api/0/projects/{organization}/{selected_project}/transactions/",
                params={"limit": max(1, min(limit, 500))},
            )
        return [compact_transaction(row) for row in rows]

    async def get_transaction(
        self,
        ctx: Context,
        transaction_id: str,
        org: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        """Get a transaction and its spans."""
        organization = self._org(org)
        selected_project = self._project(project)
        ref = self._segment(transaction_id)
        async with self._client(ctx) as client:
            raw = await client.get(
                f"/api/0/projects/{organization}/{selected_project}/transactions/{ref}/"
            )
        return compact_transaction(raw)

    async def get_trace(
        self,
        ctx: Context,
        trace_id: str,
        org: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        """Get all transactions and spans for one trace."""
        organization = self._org(org)
        selected_project = self._project(project)
        ref = self._segment(trace_id)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/traces/{ref}/"
            )

    async def get_transaction_summary(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        period: str = "24h",
        release: str | None = None,
        environment: str | None = None,
    ) -> dict[str, Any]:
        """Get p50/p95/p99, error rate and slow transaction names."""
        organization = self._org(org)
        selected_project = self._project(project)
        params: dict[str, Any] = {"period": period}
        if release:
            params["release"] = release
        if environment:
            params["environment"] = environment
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/transactions/summary/",
                params=params,
            )

    async def get_dashboard(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        period: str = "24h",
    ) -> dict[str, Any]:
        """Get a compact dashboard: issue counts, events, latency and outcomes."""
        organization = self._org(org)
        selected_project = self._optional_project(project)
        params: dict[str, Any] = {"period": period}
        if selected_project:
            params["project"] = selected_project
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/organizations/{organization}/dashboard/",
                params=params,
            )

    async def list_metrics(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        period: str = "24h",
        name: str | None = None,
    ) -> list[dict[str, Any]]:
        """List trace_metric points for a project."""
        organization = self._org(org)
        selected_project = self._project(project)
        params: dict[str, Any] = {"period": period, "limit": 500}
        if name:
            params["name"] = name
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/metrics/",
                params=params,
            )

    async def get_metric_summary(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        period: str = "24h",
    ) -> list[dict[str, Any]]:
        """Get count/sum/avg/min/max/p50/p95 by metric name."""
        organization = self._org(org)
        selected_project = self._project(project)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/metrics/summary/",
                params={"period": period},
            )

    async def list_replays(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List replay sessions for a project."""
        organization = self._org(org)
        selected_project = self._project(project)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/replays/",
                params={"limit": max(1, min(limit, 200))},
            )

    async def get_replay(
        self,
        ctx: Context,
        replay_id: str,
        org: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        """Get replay segments. Payload is raw rrweb data and may be large."""
        organization = self._org(org)
        selected_project = self._project(project)
        ref = self._segment(replay_id)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/replays/{ref}/"
            )

    async def list_profiles(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List captured profiles for a project."""
        organization = self._org(org)
        selected_project = self._project(project)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/profiles/",
                params={"limit": max(1, min(limit, 200))},
            )

    async def get_profile(
        self,
        ctx: Context,
        profile_id: str,
        org: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        """Get one raw profile payload."""
        organization = self._org(org)
        selected_project = self._project(project)
        ref = self._segment(profile_id)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/profiles/{ref}/"
            )

    async def list_alert_deliveries(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
    ) -> list[dict[str, Any]]:
        """List recent alert delivery attempts and errors."""
        organization = self._org(org)
        selected_project = self._project(project)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/projects/{organization}/{selected_project}/deliveries/"
            )

    async def search_logs(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
        level: str | None = None,
        limit: int = 50,
        query: str | None = None,
        period: str | None = None,
    ) -> list[dict[str, Any]]:
        """List recent logs, optionally filtered by project, level, text and period."""
        organization = self._org(org)
        selected_project = self._optional_project(project)
        params: dict[str, Any] = {"limit": max(1, min(limit, 500))}
        if level:
            params["level"] = level
        if query:
            params["query"] = query
        if period:
            params["period"] = period
        path = (
            f"/api/0/projects/{organization}/{self._segment(selected_project)}/logs/"
            if selected_project
            else f"/api/0/organizations/{organization}/logs/"
        )
        async with self._client(ctx) as client:
            return await client.get(path, params=params)

    async def list_releases(
        self,
        ctx: Context,
        org: str | None = None,
    ) -> list[dict[str, Any]]:
        """List releases in an organization."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            rows = await client.get(f"/api/0/organizations/{organization}/releases/")
        return [
            self._release(row)
            for row in rows
            if not self._config.project or any(self._matches_project(p) for p in row["projects"])
        ]

    async def get_release(
        self,
        ctx: Context,
        version: str,
        org: str | None = None,
    ) -> dict[str, Any]:
        """Get a release by version string."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            return await self._get_release(client, organization, version)

    async def list_monitors(
        self,
        ctx: Context,
        org: str | None = None,
    ) -> list[dict[str, Any]]:
        """List cron/uptime monitor check-ins."""
        organization = self._org(org)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/organizations/{organization}/monitors/",
                params=self._project_params(),
            )

    async def get_monitor_checks(
        self,
        ctx: Context,
        monitor_slug: str,
        org: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List recent check-ins for one monitor."""
        organization = self._org(org)
        ref = self._segment(monitor_slug)
        async with self._client(ctx) as client:
            return await client.get(
                f"/api/0/organizations/{organization}/monitors/{ref}/checks/",
                params={
                    "limit": max(1, min(limit, 500)),
                    **self._project_params(),
                },
            )

    async def get_outcomes(
        self,
        ctx: Context,
        org: str | None = None,
        project: str | None = None,
    ) -> list[dict[str, Any]]:
        """Get accepted/filtered/rate-limited outcome counts."""
        organization = self._org(org)
        selected_project = self._optional_project(project)
        path = (
            f"/api/0/projects/{organization}/{self._segment(selected_project)}/stats/"
            if selected_project
            else f"/api/0/organizations/{organization}/stats/"
        )
        async with self._client(ctx) as client:
            return await client.get(path)

    async def update_issue(
        self,
        ctx: Context,
        issue_id: int,
        org: str | None = None,
        status: str | None = None,
        assigned_to: str | None = None,
    ) -> dict[str, Any]:
        """Update issue status (unresolved/resolved/ignored) or assignee user ID."""
        if status is None and assigned_to is None:
            raise ToolError("status or assigned_to is required")
        organization = self._org(org)
        body: dict[str, Any] = {}
        if status is not None:
            if status not in ("unresolved", "resolved", "ignored"):
                raise ToolError("status must be unresolved, resolved or ignored")
            body["status"] = status
        if assigned_to is not None:
            body["assignedTo"] = assigned_to
        async with self._client(ctx) as client:
            if self._config.project:
                await self._issue(client, organization, issue_id)
            return await client.put(
                f"/api/0/organizations/{organization}/issues/{issue_id}/",
                body,
            )

    async def merge_issues(
        self,
        ctx: Context,
        target: int,
        sources: list[int],
        org: str | None = None,
    ) -> dict[str, Any]:
        """Merge source issues into a target issue inside one project."""
        if not sources:
            raise ToolError("sources must not be empty")
        if target in sources:
            raise ToolError("target cannot be a source")
        organization = self._org(org)
        async with self._client(ctx) as client:
            if self._config.project:
                await self._issue(client, organization, target)
            return await client.post(
                f"/api/0/organizations/{organization}/issues/merge/",
                {"target": target, "sources": sources},
            )

    async def add_comment(
        self,
        ctx: Context,
        issue_id: int,
        body: str,
        org: str | None = None,
    ) -> dict[str, Any]:
        """Add a comment to an issue."""
        if not body.strip():
            raise ToolError("comment body is required")
        organization = self._org(org)
        async with self._client(ctx) as client:
            if self._config.project:
                await self._issue(client, organization, issue_id)
            return await client.post(
                f"/api/0/organizations/{organization}/issues/{issue_id}/comments/",
                {"body": body},
            )


def register_read_tools(server: MCPServer, tools: McpTools) -> None:
    server.add_tool(
        tools.list_organizations,
        description="List organizations available to the current token.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_projects,
        description="List projects in an organization.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_members,
        description="List organization members with IDs, emails and roles. "
        "Use member IDs for assigned_to.",
        annotations=READ,
    )
    server.add_tool(
        tools.search_issues,
        description="Search issues with Erivo/Sentry query syntax. "
        "Start with is:unresolved, then narrow by project, release, tag or text.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_issue,
        description="Get one issue by numeric ID.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_issue_context,
        description="Get compact investigation context for an issue: details, tags, "
        "hourly stats, recent events, latest stack trace and user reports. "
        "Call this before diagnosing an issue.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_latest_investigation,
        description="Read the last saved investigation, evidence and recommended actions. "
        "Returns null without a report history. Does not start a run or contact a model.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_issue_events,
        description="List recent events for an issue.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_event,
        description="Get compact event details with exception, stack frames and breadcrumbs.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_issue_stats,
        description="Get hourly event counts for an issue.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_transactions,
        description="List recent transactions for a project.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_transaction,
        description="Get a transaction and its spans.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_trace,
        description="Get all transactions and spans for one trace.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_transaction_summary,
        description="Get p50/p95/p99, error rate and slow transaction names "
        "for a project and period.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_dashboard,
        description="Get a compact organization or project dashboard: open issues, "
        "events, latency percentiles and outcomes.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_metrics,
        description="List trace_metric points for a project.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_metric_summary,
        description="Get metric count, avg, p50 and p95 by name.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_replays,
        description="List replay sessions for a project.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_replay,
        description="Get raw replay segments for one session.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_profiles,
        description="List captured profiles for a project.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_profile,
        description="Get one raw profile payload.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_alert_deliveries,
        description="List recent alert delivery attempts, statuses and errors.",
        annotations=READ,
    )
    server.add_tool(
        tools.search_logs,
        description="List recent logs, optionally filtered by project, level, text and period.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_releases,
        description="List releases in an organization.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_release,
        description="Get a release by version string.",
        annotations=READ,
    )
    server.add_tool(
        tools.list_monitors,
        description="List cron/uptime monitors from recent check-ins.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_monitor_checks,
        description="List recent check-ins for one monitor.",
        annotations=READ,
    )
    server.add_tool(
        tools.get_outcomes,
        description="Get accepted, filtered and rate-limited event counts.",
        annotations=READ,
    )


def register_write_tools(server: MCPServer, tools: McpTools) -> None:
    server.add_tool(
        tools.update_issue,
        description="Update issue status or assignee. Requires MCP_ENABLE_WRITES=true "
        "and a token with event:write.",
        annotations=WRITE,
    )
    server.add_tool(
        tools.add_comment,
        description="Add a comment to an issue. Requires MCP_ENABLE_WRITES=true "
        "and a token with event:write.",
        annotations=WRITE,
    )
    server.add_tool(
        tools.merge_issues,
        description="Merge one or more source issues into a target issue in the same project. "
        "Requires MCP_ENABLE_WRITES=true and event:write.",
        annotations=WRITE,
    )
