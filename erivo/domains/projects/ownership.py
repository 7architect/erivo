from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import DomainError, not_found
from erivo.domains.identity.models import User
from erivo.domains.organizations.models import Team
from erivo.domains.projects.models import ExtendedOwnershipRule, OwnershipRule, Project, ProjectTeam
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.projects.schemas import OwnershipIn, OwnershipOut
from erivo.domains.teams.repository import visible_projects


class OwnershipRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def eligible_assignee(
        self,
        project_id: int,
        *,
        user_id: int | None = None,
        team_id: int | None = None,
    ) -> bool:
        if user_id is not None and team_id is None:
            statement = visible_projects(user_id).where(
                Project.id == project_id,
                select(User.id).where(User.id == user_id, User.is_active.is_(True)).exists(),
            )
        elif team_id is not None and user_id is None:
            statement = (
                select(ProjectTeam.project_id)
                .join(Project, Project.id == ProjectTeam.project_id)
                .join(Team, Team.id == ProjectTeam.team_id)
                .where(
                    ProjectTeam.project_id == project_id,
                    ProjectTeam.team_id == team_id,
                    Team.organization_id == Project.organization_id,
                )
                .with_for_update(of=ProjectTeam, read=True, key_share=True)
            )
        else:
            return False
        return await self._session.scalar(statement) is not None

    async def list_rules(self, project_id: int, *, active: bool = False) -> list[OwnershipOut]:
        legacy = select(OwnershipRule).where(OwnershipRule.project_id == project_id)
        extended = select(ExtendedOwnershipRule).where(
            ExtendedOwnershipRule.project_id == project_id
        )
        if active:
            legacy = legacy.where(OwnershipRule.is_active.is_(True))
            extended = extended.where(ExtendedOwnershipRule.is_active.is_(True))
        old_rules = await self._session.scalars(legacy.order_by(OwnershipRule.id))
        new_rules = await self._session.scalars(
            extended.order_by(
                ExtendedOwnershipRule.source.asc().nulls_first(),
                ExtendedOwnershipRule.position,
                ExtendedOwnershipRule.id,
            )
        )
        return [_rule_out(rule) for rule in (*old_rules, *new_rules)]

    async def create_manual(self, project_id: int, body: OwnershipIn) -> OwnershipOut:
        if not await self.eligible_assignee(
            project_id, user_id=body.assignee_user_id, team_id=body.assignee_team_id
        ):
            raise not_found()
        values = body.model_dump()
        if body.assignee_team_id is None:
            values.pop("assignee_team_id")
            rule: OwnershipRule | ExtendedOwnershipRule = OwnershipRule(
                project_id=project_id, **values
            )
        else:
            rule = ExtendedOwnershipRule(project_id=project_id, **values)
        self._session.add(rule)
        await self._session.flush()
        return _rule_out(rule)

    async def delete_rule(self, project_id: int, rule_id: int) -> None:
        if rule_id < 0:
            rule: OwnershipRule | ExtendedOwnershipRule | None = await self._session.get(
                ExtendedOwnershipRule, -rule_id
            )
        else:
            rule = await self._session.get(OwnershipRule, rule_id)
        if rule is None or rule.project_id != project_id:
            raise not_found()
        await self._session.delete(rule)

    async def sync_codeowners(
        self, project_id: int, source: str, rules: list[OwnershipIn]
    ) -> list[OwnershipOut]:
        if not source or len(source) > 500:
            raise DomainError(422, "invalid_codeowners", "Invalid CODEOWNERS source")
        # Serializes concurrent imports and follows the pipeline's project-before-issue order.
        if not await ProjectRepository(self._session).lock_many([project_id]):
            raise not_found()
        checked: set[tuple[int | None, int | None]] = set()
        for rule in rules:
            if (
                rule.matcher != "path"
                or rule.pattern.startswith(("!", "#"))
                or any(char in rule.pattern for char in "[]\\")
                or not rule.pattern.strip("/ ")
            ):
                raise DomainError(422, "invalid_codeowners", "Unsupported CODEOWNERS pattern")
            target = (rule.assignee_user_id, rule.assignee_team_id)
            if target not in checked and not await self.eligible_assignee(
                project_id, user_id=target[0], team_id=target[1]
            ):
                raise not_found()
            checked.add(target)
        existing = await self._session.scalars(
            select(ExtendedOwnershipRule)
            .where(
                ExtendedOwnershipRule.project_id == project_id,
                ExtendedOwnershipRule.source == source,
            )
            .order_by(ExtendedOwnershipRule.id)
        )
        by_key: dict[tuple[int | None, str, int | None, int | None], ExtendedOwnershipRule] = {}
        for row in existing:
            row.is_active = False
            by_key[(row.position, row.pattern, row.assignee_user_id, row.assignee_team_id)] = row
        result: list[ExtendedOwnershipRule] = []
        for position, body in enumerate(rules):
            key = (position, body.pattern, body.assignee_user_id, body.assignee_team_id)
            row = by_key.get(key)
            if row is None:
                row = ExtendedOwnershipRule(
                    project_id=project_id, source=source, position=position, **body.model_dump()
                )
                self._session.add(row)
            else:
                row.is_active = body.is_active
            result.append(row)
        await self._session.flush()
        return [_rule_out(row) for row in result]


def _rule_out(rule: OwnershipRule | ExtendedOwnershipRule) -> OwnershipOut:
    result = OwnershipOut.model_validate(rule)
    if isinstance(rule, ExtendedOwnershipRule):
        result.id = -result.id
    return result
