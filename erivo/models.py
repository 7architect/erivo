from erivo.core.db import Base
from erivo.domains.alerts.models import (
    AlertDelivery,
    AlertIncident,
    AlertIncidentTransition,
    AlertRule,
    NotificationOutbox,
    NotificationTrigger,
)
from erivo.domains.audit.models import AuditEntry
from erivo.domains.autofix.models import AutoFixCluster, AutoFixConfig, AutoFixRun
from erivo.domains.cron.models import CronMonitor, CronRun
from erivo.domains.dashboard.models import Dashboard
from erivo.domains.discover.models import SavedDiscoverQuery
from erivo.domains.events.models import Attachment, Event, EventReceipt
from erivo.domains.fingerprints.models import FingerprintOccurrence, FingerprintRoute
from erivo.domains.identity.models import ApiToken, Authenticator, User
from erivo.domains.investigation.models import InvestigationRun
from erivo.domains.issues.models import (
    Issue,
    IssueComment,
    IssueFingerprint,
    IssueOccurrence,
    IssueStatBucket,
    IssueTagValue,
    IssueTeamAssignment,
    IssueView,
    IssueViewFilters,
)
from erivo.domains.organizations.models import (
    Invitation,
    Membership,
    Organization,
    Team,
    TeamMember,
)
from erivo.domains.outcomes.models import Outcome
from erivo.domains.performance.models import PerformanceCheck, PerformanceRegression
from erivo.domains.projects.models import (
    ExtendedOwnershipRule,
    OwnershipRule,
    Project,
    ProjectKey,
    ProjectTeam,
)
from erivo.domains.releases.models import (
    ArtifactBundle,
    DebugFile,
    FileBlob,
    Release,
    ReleaseDeploy,
    ReleaseDeployProject,
    ReleaseFile,
    ReleaseFileProject,
    ReleaseIssueFix,
    ReleaseProject,
)
from erivo.domains.scim.models import ScimGroup, ScimGroupMember, ScimUser
from erivo.domains.sso.models import SsoBinding
from erivo.domains.teams.models import PrivateProject
from erivo.domains.telemetry.models import (
    CheckIn,
    LogRecord,
    MetricPoint,
    ProfileRecord,
    ReplaySegment,
    Session,
    SessionAggregate,
    Transaction,
    UptimeCheckDetails,
    UptimeMonitor,
    UptimeMonitorOptions,
    UserReport,
)

metadata = Base.metadata

__all__ = [
    "AlertDelivery",
    "AlertIncident",
    "AlertIncidentTransition",
    "AlertRule",
    "ApiToken",
    "ArtifactBundle",
    "Attachment",
    "AuditEntry",
    "Authenticator",
    "AutoFixCluster",
    "AutoFixConfig",
    "AutoFixRun",
    "CheckIn",
    "CronMonitor",
    "CronRun",
    "Dashboard",
    "DebugFile",
    "Event",
    "EventReceipt",
    "ExtendedOwnershipRule",
    "FileBlob",
    "FingerprintOccurrence",
    "FingerprintRoute",
    "InvestigationRun",
    "Invitation",
    "Issue",
    "IssueComment",
    "IssueFingerprint",
    "IssueOccurrence",
    "IssueStatBucket",
    "IssueTagValue",
    "IssueTeamAssignment",
    "IssueView",
    "IssueViewFilters",
    "LogRecord",
    "Membership",
    "MetricPoint",
    "NotificationOutbox",
    "NotificationTrigger",
    "Organization",
    "Outcome",
    "OwnershipRule",
    "PerformanceCheck",
    "PerformanceRegression",
    "PrivateProject",
    "ProfileRecord",
    "Project",
    "ProjectKey",
    "ProjectTeam",
    "Release",
    "ReleaseDeploy",
    "ReleaseDeployProject",
    "ReleaseFile",
    "ReleaseFileProject",
    "ReleaseIssueFix",
    "ReleaseProject",
    "ReplaySegment",
    "SavedDiscoverQuery",
    "ScimGroup",
    "ScimGroupMember",
    "ScimUser",
    "Session",
    "SessionAggregate",
    "SsoBinding",
    "Team",
    "TeamMember",
    "Transaction",
    "UptimeCheckDetails",
    "UptimeMonitor",
    "UptimeMonitorOptions",
    "User",
    "UserReport",
]
