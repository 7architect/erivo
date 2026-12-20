import { z } from "zod";

export const repositoryFields = {
	repositoryUrl: z
		.string()
		.trim()
		.refine(
			url =>
				!url ||
				(/^https:\/\/(github\.com\/[\w.-]+|gitlab\.com(?:\/[\w.-]+)+)\/[\w.-]+\/?$/i.test(url) &&
					!url.split("/").some(part => part === "." || part === "..")),
		),
	branch: z
		.string()
		.trim()
		.max(200)
		.refine(
			value =>
				!value || (/^[\w.-]+(?:\/[\w.-]+)*$/.test(value) && !value.includes("..") && value !== "."),
		),
};

export function repositoryPayload(url: string, branch: string) {
	if (!url) return undefined;
	return {
		provider: new URL(url).hostname === "github.com" ? "github" : "gitlab",
		url,
		branch: branch || "main",
	};
}
