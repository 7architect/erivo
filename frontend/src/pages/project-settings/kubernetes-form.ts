const maxBytes = 64 * 1024;

export function validNamespace(name: string) {
	return (
		name.length <= 63 &&
		name !== "default" &&
		!name.startsWith("kube-") &&
		/^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/.test(name)
	);
}

export function validConfigSize(size: number) {
	return size > 0 && size <= maxBytes;
}

export async function readConfig(file: File) {
	if (!validConfigSize(file.size)) return null;
	try {
		const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
		return text.trim() && !text.includes("\0") ? text : null;
	} catch {
		return null;
	}
}

// Only these public codes may reach the UI. Parser and API messages can contain credentials.
const knownReasons = [
	"invalid_kubeconfig",
	"service_account_required",
	"kubernetes_denied",
	"kubernetes_unavailable",
	"kubernetes_owner_conflict",
	"kubernetes_config_drift",
	"kubernetes_invalid_namespace",
	"autofix_unavailable",
	"kubernetes_rejected",
	"smoke_failed",
	"smoke_timeout",
	"kubernetes_worker_identity",
] as const;

export function connectionReason(value: unknown) {
	return knownReasons.find(reason => reason === value) ?? "unknown";
}

export function responseReason(error: unknown) {
	return connectionReason(
		error && typeof error === "object" && "code" in error ? error.code : null,
	);
}
