from erivo.core.db import Base
from erivo.domains.alerts.models import (
    AlertDelivery,
    AlertRule,
    NotificationOutbox,
)
from erivo.domains.dashboard.models import Dashboard
from erivo.domains.events.models import Attachment, Event, EventReceipt
from erivo.domains.identity.models import ApiToken, User
from erivo.domains.issues.models import (
    Issue,
    IssueComment,
    IssueFingerprint,
    IssueOccurrence,
    IssueStatBucket,
    IssueTagValue,
    IssueView,
)
from erivo.domains.organizations.models import (
    Invitation,
    Membership,
    Organization,
    Team,
    TeamMember,
)
from erivo.domains.outcomes.models import Outcome
from erivo.domains.projects.models import OwnershipRule, Project, ProjectKey, ProjectTeam
from erivo.domains.releases.models import (
    ArtifactBundle,
    DebugFile,
    FileBlob,
    Release,
    ReleaseFile,
    ReleaseProject,
)
from erivo.domains.telemetry.models import (
    CheckIn,
    LogRecord,
    MetricPoint,
    ProfileRecord,
    ReplaySegment,
    Session,
    Transaction,
    UptimeMonitor,
    UserReport,
)

metadata = Base.metadata

__all__ = [
    "AlertDelivery",
    "AlertRule",
    "ApiToken",
    "ArtifactBundle",
    "Attachment",
    "CheckIn",
    "Dashboard",
    "DebugFile",
    "Event",
    "EventReceipt",
    "FileBlob",
    "Invitation",
    "Issue",
    "IssueComment",
    "IssueFingerprint",
    "IssueOccurrence",
    "IssueStatBucket",
    "IssueTagValue",
    "IssueView",
    "LogRecord",
    "Membership",
    "MetricPoint",
    "NotificationOutbox",
    "Organization",
    "Outcome",
    "OwnershipRule",
    "ProfileRecord",
    "Project",
    "ProjectKey",
    "ProjectTeam",
    "Release",
    "ReleaseFile",
    "ReleaseProject",
    "ReplaySegment",
    "Session",
    "Team",
    "TeamMember",
    "Transaction",
    "UptimeMonitor",
    "User",
    "UserReport",
]
