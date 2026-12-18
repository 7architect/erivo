from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter

from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.teams.schemas import (
    ProjectPrivacyUpdate,
    ProjectTeamsOut,
    TeamCreate,
    TeamMemberOut,
    TeamOut,
    TeamUpdate,
)
from erivo.domains.teams.service import TeamsService

router = APIRouter(route_class=DishkaRoute, tags=["teams"])


@router.get("/organizations/{org}/teams/")
async def list_teams(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> list[TeamOut]:
    user.require_scope("org:read", "org:write", "org:admin")
    return [TeamOut.model_validate(team) for team in await service.list_teams(user, org)]


@router.post("/organizations/{org}/teams/", status_code=201)
async def create_team(
    org: str,
    body: TeamCreate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> TeamOut:
    user.require_scope("org:write", "org:admin")
    return TeamOut.model_validate(await service.create_team(user, org, body.slug, body.name))


@router.get("/teams/{org}/{team}/")
async def get_team(
    org: str,
    team: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> TeamOut:
    user.require_scope("org:read", "org:write", "org:admin")
    return TeamOut.model_validate(await service.get_team(user, org, team))


@router.put("/teams/{org}/{team}/")
async def update_team(
    org: str,
    team: str,
    body: TeamUpdate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> TeamOut:
    user.require_scope("org:write", "org:admin")
    return TeamOut.model_validate(
        await service.update_team(user, org, team, new_slug=body.slug, name=body.name)
    )


@router.delete("/teams/{org}/{team}/", status_code=204)
async def delete_team(
    org: str,
    team: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> None:
    user.require_scope("org:write", "org:admin")
    await service.delete_team(user, org, team)


@router.get("/teams/{org}/{team}/members/")
async def list_team_members(
    org: str,
    team: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> list[TeamMemberOut]:
    user.require_scope("org:read", "org:write", "org:admin")
    return [
        TeamMemberOut.model_validate(member)
        for member in await service.list_members(user, org, team)
    ]


@router.put("/teams/{org}/{team}/members/{member_id}/", status_code=204)
async def add_team_member(
    org: str,
    team: str,
    member_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> None:
    user.require_scope("org:write", "org:admin")
    await service.add_member(user, org, team, member_id)


@router.delete("/teams/{org}/{team}/members/{member_id}/", status_code=204)
async def remove_team_member(
    org: str,
    team: str,
    member_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> None:
    user.require_scope("org:write", "org:admin")
    await service.remove_member(user, org, team, member_id)


@router.get("/projects/{org}/{project}/teams/")
async def list_project_teams(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> ProjectTeamsOut:
    user.require_scope("project:read", "project:write", "project:admin")
    return ProjectTeamsOut.model_validate(await service.project_teams(user, org, project))


@router.put("/projects/{org}/{project}/teams/{team}/", status_code=204)
async def attach_project_team(
    org: str,
    project: str,
    team: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> None:
    user.require_scope("project:write", "project:admin")
    await service.attach_team(user, org, project, team)


@router.delete("/projects/{org}/{project}/teams/{team}/", status_code=204)
async def detach_project_team(
    org: str,
    project: str,
    team: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> None:
    user.require_scope("project:write", "project:admin")
    await service.detach_team(user, org, project, team)


@router.put("/projects/{org}/{project}/privacy/")
async def update_project_privacy(
    org: str,
    project: str,
    body: ProjectPrivacyUpdate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TeamsService],
) -> ProjectTeamsOut:
    user.require_scope("project:write", "project:admin")
    return ProjectTeamsOut.model_validate(
        await service.set_private(user, org, project, body.is_private)
    )
