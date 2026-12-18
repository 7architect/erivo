import { useMutation, useQuery } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { apiBaseUrl, apiClient } from "@/shared/api/client";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { saveAuthReturn } from "@/shared/lib/auth-return";

function sameOrigin() {
	return location.protocol === "https:" && new URL(apiBaseUrl, location.origin).origin === location.origin;
}

export function useSso(from: string, finish: (token: string) => Promise<void>) {
	const { t } = useTranslation();
	const navigate = useNavigate();
	const code = useRef("");
	const [phase, setPhase] = useState<"idle" | "verifying" | "otp">("idle");
	const [error, setError] = useState<unknown>(null);
	const options = useQuery({
		queryKey: ["sso", "options"],
		queryFn: () => unwrap(apiClient.GET("/api/0/auth/sso/options/")),
		enabled: phase === "idle",
	});
	const start = useMutation({
		mutationFn: async (protocol: "oidc" | "saml") => {
			if (!sameOrigin()) throw new Error(t("sso.sameOrigin"));
			const { url } = await unwrap(apiClient.POST("/api/0/auth/sso/{protocol}/start/", {
				params: { path: { protocol } }, mode: "same-origin", redirect: "error",
			}));
			if (!/^https:\/\/[^/@?#]+(?:[/?]|$)/i.test(url) || /[\s\p{Cc}\\#]/u.test(url) || !URL.canParse(url)) {
				throw new Error(t("sso.invalidUrl"));
			}
			saveAuthReturn(from);
			window.location.assign(url);
		},
		onMutate: () => setError(null),
	});

	function reset() {
		code.current = "";
		setPhase("idle");
		setError(null);
	}

	// Never put the handoff or OTP into the mutation cache, router state or storage.
	async function exchange(otp?: string) {
		setPhase("verifying");
		setError(null);
		try {
			if (!sameOrigin()) throw new Error(t("sso.sameOrigin"));
			const issued = await unwrap(apiClient.POST("/api/0/auth/sso/exchange/", {
				body: { code: code.current, otp }, mode: "same-origin", redirect: "error",
			}));
			code.current = "";
			await finish(issued.token);
		} catch (cause) {
			if (cause instanceof ApiError && (cause.code === "code_required" || cause.code === "invalid_code")) {
				setPhase("otp");
				if (cause.code === "invalid_code") setError(t("security.invalidCode"));
				return;
			}
			reset();
			if (cause instanceof ApiError && cause.code === "sso_invalid") setError(t("sso.failed"));
			else if (cause instanceof ApiError && cause.status === 429) setError(t("onboarding.rateLimit"));
			else setError(cause);
		}
	}

	useLayoutEffect(() => {
		const hash = window.location.hash;
		if (!hash.startsWith("#sso_")) return;
		window.history.replaceState(window.history.state, "", "/login");
		void navigate("/login", { replace: true });
		const match = /^#sso_code=([A-Za-z0-9_-]{43})$/.exec(hash);
		if (!match) {
			setError(t("sso.failed"));
			return;
		}
		code.current = match[1];
		void exchange();
	}, []);

	return { phase, exchange, reset, start, options, error: error ?? start.error ?? options.error };
}
