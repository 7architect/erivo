from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, BackgroundTasks

from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.notification import send_link
from erivo.domains.organizations.schemas import (
    InvitationAccept,
    InvitationCreate,
    InvitationOut,
    MemberOut,
    MembershipOut,
    MemberUpdate,
    OrganizationCreate,
    OrganizationDetail,
    OrganizationSummary,
    OrganizationUpdate,
)
from erivo.domains.organizations.service import OrganizationService

router = APIRouter(route_class=DishkaRoute, tags=["organizations"])


@router.get("/organizations/", response_model=list[OrganizationSummary])
async def list_organizations(
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> list[OrganizationSummary]:
    user.require_scope("org:read", "org:write", "org:admin", "org:ci")
    organizations = await service.list_organizations(user)
    return [OrganizationSummary.model_validate(organization) for organization in organizations]


@router.post("/organizations/", status_code=201, response_model=OrganizationDetail)
async def create_organization(
    body: OrganizationCreate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> OrganizationDetail:
    user.require_scope("*")
    organization = await service.create(user, body.name, body.slug)
    return OrganizationDetail.model_validate(organization)


@router.get("/organizations/{org}/", response_model=OrganizationDetail)
async def get_organization(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> OrganizationDetail:
    user.require_scope("org:read", "org:write", "org:admin", "org:ci")
    access = await service.get(user, org)
    return OrganizationDetail(
        id=access.organization.id,
        name=access.organization.name,
        slug=access.organization.slug,
        settings=access.organization.settings,
        role=access.role,
    )


@router.put("/organizations/{org}/", response_model=OrganizationDetail)
async def update_organization(
    org: str,
    body: OrganizationUpdate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> OrganizationDetail:
    user.require_scope("org:write", "org:admin")
    organization = await service.update(
        user,
        org,
        name=body.name,
        settings=body.settings,
    )
    return OrganizationDetail.model_validate(organization)


@router.get("/organizations/{org}/members/", response_model=list[MemberOut])
async def list_members(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> list[MemberOut]:
    user.require_scope("org:read", "org:write", "org:admin")
    members = await service.members(user, org)
    return [MemberOut(id=member.id, email=member.email, role=role) for member, role in members]


@router.post("/organizations/{org}/members/", status_code=201, response_model=InvitationOut)
async def invite_member(
    org: str,
    body: InvitationCreate,
    tasks: BackgroundTasks,
    settings: FromDishka[Settings],
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> InvitationOut:
    user.require_scope("org:write", "org:admin")
    invitation, token = await service.invite(user, org, body.email, body.role)
    if settings.EMAIL_URL:
        tasks.add_task(
            send_link,
            settings,
            invitation.email,
            "Join an organization on Erivo",
            f"invite?token={token}",
            "7 days",
        )
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=invitation.role,
        token=token,
    )


@router.post("/invitations/accept/", response_model=dict[str, bool])
async def accept_invitation(
    body: InvitationAccept,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> dict[str, bool]:
    user.require_scope("*")
    await service.accept_invitation(user, body.token)
    return {"accepted": True}


@router.put("/organizations/{org}/members/{member_id}/", response_model=MembershipOut)
async def update_member(
    org: str,
    member_id: int,
    body: MemberUpdate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> MembershipOut:
    user.require_scope("org:admin")
    membership = await service.update_member(user, org, member_id, body.role)
    return MembershipOut.model_validate(membership)


@router.delete("/organizations/{org}/members/{member_id}/", status_code=204)
async def delete_member(
    org: str,
    member_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[OrganizationService],
) -> None:
    user.require_scope("org:admin")
    await service.delete_member(user, org, member_id)
