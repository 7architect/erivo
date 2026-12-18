import { createBrowserRouter, Navigate } from "react-router";
import { AppLayout } from "@/app/app-layout";
import { RequireAuth } from "@/app/require-auth";
import { FullPageLoading } from "@/components/loading";


export const router = createBrowserRouter([
	{ path: "/reset-password", lazy: async () => ({ Component: (await import("@/pages/login/recovery-page")).RecoveryPage }) },
	{ path: "/login", lazy: async () => ({ Component: (await import("@/pages/login/login-page")).LoginPage }) },
	{ path: "/register", lazy: async () => ({ Component: (await import("@/pages/register/register-page")).RegisterPage }) },
	{
		element: <RequireAuth />,
		HydrateFallback: FullPageLoading,
		children: [
			{ path: "/invite", lazy: async () => ({ Component: (await import("@/pages/invite/invite-page")).InvitePage }) },
			{
				element: <AppLayout />,
				children: [
					{ index: true, lazy: async () => ({ Component: (await import("@/pages/organizations/organizations-page")).OrganizationsPage }) },
					{ path: "account", lazy: async () => ({ Component: (await import("@/pages/account/account-page")).AccountPage }) },
					{
						path: "o/:org",
						children: [
							{ index: true, element: <Navigate to="overview" replace /> },
							{ path: "overview", lazy: async () => ({ Component: (await import("@/pages/overview/overview-page")).OverviewPage }) },
							{ path: "issues", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/issues/issues-page")).IssuesPage }) },
							{ path: "issues/:issueId", lazy: async () => ({ Component: (await import("@/pages/issue-detail/issue-detail-page")).IssueDetailPage }) },
							{ path: "live", lazy: async () => ({ Component: (await import("@/pages/live/live-page")).LivePage }) },
							{ path: "dashboards", lazy: async () => ({ Component: (await import("@/pages/dashboards/dashboards-page")).DashboardsPage }) },
							{ path: "dashboards/new", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/dashboards/dashboard-editor-page")).DashboardEditorPage }) },
							{ path: "dashboards/:dashboardId/edit", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/dashboards/dashboard-editor-page")).DashboardEditorPage }) },
							{ path: "dashboards/:dashboardId", lazy: async () => ({ Component: (await import("@/pages/dashboards/dashboards-page")).DashboardsPage }) },
							{ path: "projects", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/projects/projects-page")).ProjectsPage }) },
							{ path: "logs", handle: { layout: "explorer" }, lazy: async () => ({ Component: (await import("@/pages/logs/logs-page")).LogsPage }) },
							{ path: "releases", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/releases/releases-page")).ReleasesPage }) },
							{ path: "releases/:version", lazy: async () => ({ Component: (await import("@/pages/release-detail/release-detail-page")).ReleaseDetailPage }) },
							{ path: "monitors", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/check-ins/check-ins-page")).CheckInsPage }) },
							{ path: "stats", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/outcomes/outcomes-page")).OutcomesPage }) },
							{ path: "members", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/members/members-page")).MembersPage }) },
							{ path: "teams", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/teams/teams-page")).TeamsPage }) },
							{ path: "audit", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/audit/audit-page")).AuditPage }) },
							{ path: "sso", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/sso/sso-page")).SsoPage }) },
							{ path: "settings", lazy: async () => ({ Component: (await import("@/pages/organization-settings/organization-settings-page")).OrganizationSettingsPage }) },
							{
								path: "p/:project",
								lazy: async () => ({ Component: (await import("@/pages/project-layout/project-layout")).ProjectLayout }),
								children: [
									{ index: true, lazy: async () => ({ Component: (await import("@/pages/project-overview/project-overview-page")).ProjectOverviewPage }) },
									{ path: "keys", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-keys/project-keys-page")).ProjectKeysPage }) },
									{ path: "ownership", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-ownership/project-ownership-page")).ProjectOwnershipPage }) },
									{ path: "alerts", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-alerts/project-alerts-page")).ProjectAlertsPage }) },
									{ path: "debug-files", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-debug-files/project-debug-files-page")).ProjectDebugFilesPage }) },
									{ path: "settings", lazy: async () => ({ Component: (await import("@/pages/project-settings/project-settings-page")).ProjectSettingsPage }) },
									{ path: "transactions", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-transactions/project-transactions-page")).ProjectTransactionsPage }) },
									{
										path: "transactions/:transactionId",
										lazy: async () => ({ Component: (await import("@/pages/transaction-detail/transaction-detail-page")).TransactionDetailPage }),
									},
									{ path: "traces/:traceId", lazy: async () => ({ Component: (await import("@/pages/trace-detail/trace-detail-page")).TraceDetailPage }) },
									{ path: "metrics", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-metrics/project-metrics-page")).ProjectMetricsPage }) },
									{ path: "discover", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/discover/discover-page")).DiscoverPage }) },
									{ path: "replays", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-replays/project-replays-page")).ProjectReplaysPage }) },
									{ path: "replays/:replayId", lazy: async () => ({ Component: (await import("@/pages/replay-detail/replay-detail-page")).ReplayDetailPage }) },
									{ path: "profiles", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-profiles/project-profiles-page")).ProjectProfilesPage }) },
									{ path: "profiles/:profileId", lazy: async () => ({ Component: (await import("@/pages/profile-detail/profile-detail-page")).ProfileDetailPage }) },
									{ path: "cron", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/check-ins/project-cron-page")).ProjectCronPage }) },
									{ path: "uptime", handle: { layout: "wide" }, lazy: async () => ({ Component: (await import("@/pages/project-uptime/project-uptime-page")).ProjectUptimePage }) },
								],
							},
						],
					},
				],
			},
		],
	},
	{ path: "*", lazy: async () => ({ Component: (await import("@/pages/not-found/not-found-page")).NotFoundPage }) },
]);
