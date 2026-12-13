import { queryOptions } from "@tanstack/react-query";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import type { ApiTokenScope, Credentials } from "@/entities/session/types";

export const sessionKeys = {
	me: ["session", "me"] as const,
	tokens: ["session", "tokens"] as const,
};

export const meQuery = () =>
	queryOptions({
		queryKey: sessionKeys.me,
		queryFn: () => unwrap(apiClient.GET("/api/0/auth/me/")),
		staleTime: 60_000,
	});

export const apiTokensQuery = () =>
	queryOptions({
		queryKey: sessionKeys.tokens,
		queryFn: () => unwrap(apiClient.GET("/api/0/auth/tokens/")),
	});

export const optionsQuery = () => queryOptions({
	queryKey: ["auth", "options"],
	queryFn: () => unwrap(apiClient.GET("/api/0/auth/options/")),
});

export const securityQuery = () => queryOptions({
	queryKey: ["session", "security"],
	queryFn: () => unwrap(apiClient.GET("/api/0/auth/security/")),
});

export const sessionApi = {
	requestReset: (email: string) =>
		unwrap(apiClient.POST("/api/0/auth/password/request/", { body: { email } })),
	resetPassword: (token: string, password: string) =>
		unwrap(apiClient.POST("/api/0/auth/password/reset/", { body: { token, password } })),
	endSessions: () => unwrap(apiClient.POST("/api/0/auth/sessions/end/")),
	beginSetup: (password: string) =>
		unwrap(apiClient.POST("/api/0/auth/security/setup/", { body: { password } })),
	enableFactor: (password: string, code: string) =>
		unwrap(apiClient.POST("/api/0/auth/security/enable/", { body: { password, code } })),
	disableFactor: (password: string, code: string) =>
		unwrap(apiClient.POST("/api/0/auth/security/disable/", { body: { password, code } })),
	login: (body: Credentials) => unwrap(apiClient.POST("/api/0/auth/login/", { body })),
	bootstrap: (body: Credentials) => unwrap(apiClient.POST("/api/0/auth/bootstrap/", { body })),
	register: (body: { email: string; password: string; invitation?: string }) => unwrap(apiClient.POST("/api/0/auth/register/", { body })),
	logout: () => unwrap(apiClient.POST("/api/0/auth/logout/")),
	createToken: (name: string, scopes: ApiTokenScope[], expires_in_days: number) =>
		unwrap(apiClient.POST("/api/0/auth/tokens/", { body: { name, scopes, expires_in_days } })),
	revokeToken: (tokenId: number) =>
		unwrap(
			apiClient.DELETE("/api/0/auth/tokens/{token_id}/", {
				params: { path: { token_id: tokenId } },
			})
		),
};
