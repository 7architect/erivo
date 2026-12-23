import { test } from "node:test";
import assert from "node:assert/strict";
import {
	repositoryFields,
	repositoryPayload,
} from "../src/pages/project-settings/repository-form.ts";
import {
	canEnable,
	initialSettings,
	settingsPayload,
} from "../src/pages/project-settings/autofix-form.ts";
import { isActiveRun, pullRequestLink } from "../src/pages/issue-detail/autofix-run.ts";
import {
	connectionReason,
	readConfig,
	responseReason,
	validConfigSize,
	validNamespace,
} from "../src/pages/project-settings/kubernetes-form.ts";

const settings = {
	version: 4,
	provider: "openai",
	model: "model-name",
	mode: "analyze",
	harness: "hermes",
	verification: "static",
	gateway_ready: true,
	consent: true,
	profile: "python-313",
	profiles: ["python-313"],
	github_bound: true,
	has_api_key: true,
};
const values = initialSettings(settings);

test("settings preserve version and distinguish keeping, rotating and removing a key", () => {
	assert.deepEqual(settingsPayload(values, "", false, null), {
		version: 4,
		provider: "openai",
		model: "model-name",
		mode: "analyze",
		harness: "hermes",
		verification: "static",
		consent: true,
		profile: "python-313",
	});
	assert.equal(settingsPayload(values, "  replacement ", false, null).api_key, "replacement");
	const remove = settingsPayload({ ...values, mode: "disabled" }, "", true, null);
	assert.equal(remove.api_key, "");
	assert.equal(remove.consent, false);
});

test("activation requires a ready project, binding, explicit consent, key and a valid model and profile", () => {
	assert.equal(canEnable(settings, values, true, true), true);
	for (const change of [{ consent: false }, { model: " " }, { profile: "unknown" }]) {
		assert.equal(canEnable(settings, { ...values, ...change }, true, true), false);
	}
	assert.equal(canEnable({ ...settings, github_bound: false }, values, true, true), false);
	assert.equal(canEnable(settings, values, false, true), false);
	assert.equal(canEnable(settings, values, true, false), false);
});

test("native suggestions work without Kubernetes, but runner checks cannot bypass setup", () => {
	const lite = { ...settings, profiles: [], gateway_ready: false };
	const suggest = { ...values, mode: "suggest", harness: "native", profile: "" };
	assert.equal(canEnable(lite, suggest, true, true), true);
	assert.equal(canEnable(lite, { ...suggest, verification: "runner" }, true, true), false);
	assert.equal(canEnable({ ...settings, gateway_ready: false }, values, true, true), false);
	assert.equal(canEnable(settings, { ...values, mode: "suggest" }, true, true), true);
	assert.equal(canEnable(settings, { ...values, verification: "runner" }, true, true), false);
	assert.equal(
		canEnable(settings, { ...values, mode: "suggest", verification: "runner" }, true, true),
		true,
	);
	assert.equal(canEnable(lite, { ...suggest, verification: "ci" }, true, true), false);
	assert.equal(
		canEnable(lite, { ...suggest, mode: "draft_pr", verification: "ci" }, true, true),
		true,
	);
});

test("compatible providers require an operator-configured destination", () => {
	const compatible = { ...values, provider: "compatible" };
	assert.equal(canEnable(settings, compatible, true, true), false);
	const endpoint = "https://example.test/v1";
	assert.equal(canEnable({ ...settings, compatible_url: endpoint }, compatible, true, true), true);
	assert.equal(settingsPayload(compatible, "key", false, endpoint).compatible_url, endpoint);
	assert.equal(settingsPayload(values, "key", false, endpoint).compatible_url, undefined);
});

test("poll only for live attempts", () => {
	for (const status of ["queued", "running"]) assert.equal(isActiveRun({ status }), true);
	for (const status of ["succeeded", "failed", "cancelled"])
		assert.equal(isActiveRun({ status }), false);
});

test("only direct HTTPS links to GitHub pull requests are rendered", () => {
	const href = "https://github.com/octo-org/sample.repo/pull/42";
	assert.deepEqual(pullRequestLink(href), { href, number: "42" });
	for (const link of [
		null,
		"javascript:alert(1)",
		"https://github.com@other.site/octo/repo/pull/1",
		"https://github.com/owner/../pull/1",
		"https://github.com.evil/owner/repo/pull/1",
		"https://github.com/org/repo/issues/1",
		"http://github.com/org/repo/pull/1",
		href + "?redirect=1",
	]) {
		assert.equal(pullRequestLink(link), null);
	}
});

test("Kubernetes jobs require a dedicated DNS namespace", () => {
	for (const ns of ["erivo-autofix", "jobs-1", "a", "x".repeat(63)]) {
		assert.equal(validNamespace(ns), true);
	}
	for (const ns of [
		"",
		"default",
		"kube-system",
		"A",
		"a_b",
		"a.b",
		"a b",
		"-x",
		"x-",
		"x".repeat(64),
	]) {
		assert.equal(validNamespace(ns), false);
	}
});

test("reject empty and oversized Kubernetes files before reading their content", async () => {
	assert.equal(validConfigSize(64 * 1024), true);
	for (const size of [0, 64 * 1024 + 1]) {
		let read = false;
		const file = {
			size,
			arrayBuffer() {
				read = true;
			},
		};
		assert.equal(await readConfig(file), null);
		assert.equal(read, false);
	}
});

test("read UTF-8 YAML and JSON verbatim and discard binary or unreadable files", async () => {
	for (const text of ["kind: Config\n", '{"kind":"Config"}', "x".repeat(64 * 1024)]) {
		assert.equal(await readConfig(new File([text], "test.yaml")), text);
	}
	for (const value of ["  \n", "binary\0data", Uint8Array.of(0xff)]) {
		assert.equal(await readConfig(new File([value], "test.yaml")), null);
	}
	assert.equal(
		await readConfig({
			size: 32,
			arrayBuffer() {
				throw new Error("private");
			},
		}),
		null,
	);
});

test("Kubernetes errors expose only known public reason codes", () => {
	assert.equal(
		responseReason({ code: "invalid_kubeconfig", detail: "sensitive data" }),
		"invalid_kubeconfig",
	);
	assert.equal(connectionReason("kubernetes_owner_conflict"), "kubernetes_owner_conflict");
	for (const value of [
		null,
		404,
		"invalid_kubeconfig: credentials",
		"__proto__",
		{ code: "untrusted message" },
	]) {
		assert.equal(connectionReason(value), "unknown");
		assert.equal(responseReason(value), "unknown");
	}
});

test("repository form handles removal, branch defaults and nested GitLab groups", () => {
	const github = "https://github.com/team/app";
	const gitlab = "https://gitlab.com/team/subgroup/app";
	assert.equal(repositoryPayload("", "main"), undefined);
	assert.deepEqual(repositoryPayload(github, ""), {
		provider: "github",
		url: github,
		branch: "main",
	});
	assert.deepEqual(repositoryPayload(gitlab, "release/v1"), {
		provider: "gitlab",
		url: gitlab,
		branch: "release/v1",
	});
	assert.equal(repositoryFields.repositoryUrl.safeParse(gitlab).success, true);
	assert.equal(
		repositoryFields.repositoryUrl.safeParse("https://gitlab.com/team/../app").success,
		false,
	);
	assert.equal(repositoryFields.branch.safeParse("../main").success, false);
});
