import { test } from "node:test";
import assert from "node:assert/strict";
import { canEnable, initialSettings, settingsPayload } from "../src/pages/project-settings/autofix-form.ts";
import { isActiveRun, pullRequestLink } from "../src/pages/issue-detail/autofix-run.ts";

const settings = {
	version: 4, provider: "openai", model: "model-name", mode: "analyze", consent: true,
	profile: "python-313", profiles: ["python-313"], github_bound: true, has_api_key: true,
};
const values = initialSettings(settings);

test("settings preserve version and distinguish keeping, rotating and removing a key", () => {
	assert.deepEqual(settingsPayload(values, "", false), {
		version: 4, provider: "openai", model: "model-name", mode: "analyze", consent: true, profile: "python-313",
	});
	assert.equal(settingsPayload(values, "  replacement ", false).api_key, "replacement");
	const remove = settingsPayload({ ...values, mode: "disabled" }, "", true);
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

test("poll only for live attempts", () => {
	for (const status of ["queued", "running"]) assert.equal(isActiveRun({ status }), true);
	for (const status of ["succeeded", "failed", "cancelled"]) assert.equal(isActiveRun({ status }), false);
});

test("only direct HTTPS links to GitHub pull requests are rendered", () => {
	const href = "https://github.com/octo-org/sample.repo/pull/42";
	assert.deepEqual(pullRequestLink(href), { href, number: "42" });
	for (const link of [null, "javascript:alert(1)", "https://github.com@other.site/octo/repo/pull/1",
		"https://github.com/owner/../pull/1", "https://github.com.evil/owner/repo/pull/1",
		"https://github.com/org/repo/issues/1", "http://github.com/org/repo/pull/1", href + "?redirect=1"]) {
		assert.equal(pullRequestLink(link), null);
	}
});
