export function isOrganizationOwner(role: string | null | undefined) {
	return role === "owner";
}

export function canChangeMemberRole(
	viewerRole: string | null | undefined,
	memberRole: string
) {
	return isOrganizationOwner(viewerRole) && (memberRole === "member" || memberRole === "manager");
}
