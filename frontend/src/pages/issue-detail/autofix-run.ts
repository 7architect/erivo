import type { components } from "@/shared/api/schema";

type Run = components["schemas"]["AutoFixRunOut"];

export function isActiveRun({ status }: Pick<Run, "status">) {
	return status === "queued" || status === "running";
}

export function pullRequestLink(url: string | null) {
	// Only links generated for github.com pull requests are expected here.
	const match = url?.match(
		/^https:\/\/github\.com\/[\w-]+\/(?!\.{1,2}\/)[\w.-]+\/pull\/([1-9]\d*)$/,
	);
	return match ? { href: match[0], number: match[1] } : null;
}
