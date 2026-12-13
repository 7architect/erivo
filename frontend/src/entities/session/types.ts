import type { components } from "@/shared/api/schema";

export type Me = components["schemas"]["MeOut"];
export type ApiToken = components["schemas"]["TokenOut"];
export type IssuedToken = components["schemas"]["IssuedTokenOut"];
export type Credentials = components["schemas"]["SignIn"];

export const apiTokenScopes = [
	"org:read",
	"org:ci",
	"project:read",
	"project:write",
	"project:admin",
	"project:releases",
	"event:read",
	"event:write",
	"event:admin",
] as const;

export type ApiTokenScope = (typeof apiTokenScopes)[number];
