from typing import cast

from sqlalchemy import Select, select

from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.models import Project


def project_scope(user: AuthenticatedUser, organization_id: int) -> Select[tuple[int]]:
    from erivo.domains.teams.repository import visible_projects

    statement = select(Project.id) if user.is_superuser else visible_projects(user.id)
    statement = statement.where(Project.organization_id == organization_id).correlate(None)
    return cast(Select[tuple[int]], statement)
