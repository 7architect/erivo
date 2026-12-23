import { createHighlighterCore } from "shiki/core";
import { createJavaScriptRegexEngine } from "shiki/engine/javascript";

const languages = {
	bash: () => import("shiki/langs/shellscript.mjs"),
	c: () => import("shiki/langs/c.mjs"),
	cpp: () => import("shiki/langs/cpp.mjs"),
	csharp: () => import("shiki/langs/csharp.mjs"),
	css: () => import("shiki/langs/css.mjs"),
	diff: () => import("shiki/langs/diff.mjs"),
	go: () => import("shiki/langs/go.mjs"),
	html: () => import("shiki/langs/html.mjs"),
	java: () => import("shiki/langs/java.mjs"),
	javascript: () => import("shiki/langs/javascript.mjs"),
	json: () => import("shiki/langs/json.mjs"),
	jsx: () => import("shiki/langs/jsx.mjs"),
	kotlin: () => import("shiki/langs/kotlin.mjs"),
	php: () => import("shiki/langs/php.mjs"),
	python: () => import("shiki/langs/python.mjs"),
	ruby: () => import("shiki/langs/ruby.mjs"),
	rust: () => import("shiki/langs/rust.mjs"),
	sql: () => import("shiki/langs/sql.mjs"),
	swift: () => import("shiki/langs/swift.mjs"),
	tsx: () => import("shiki/langs/tsx.mjs"),
	typescript: () => import("shiki/langs/typescript.mjs"),
	yaml: () => import("shiki/langs/yaml.mjs"),
};

type Language = keyof typeof languages;
export type CodeColorTheme = "github-dark" | "github-light";
const aliases: Record<string, Language> = {
	cc: "cpp", cs: "csharp", cxx: "cpp", hpp: "cpp", js: "javascript",
	cjs: "javascript", mjs: "javascript", node: "javascript", kt: "kotlin",
	kts: "kotlin", py: "python", rb: "ruby", rs: "rust", sh: "bash",
	ts: "typescript", mts: "typescript", cts: "typescript", yml: "yaml",
};

function languageId(value?: string) {
	const name = value?.toLowerCase() ?? "";
	if (Object.hasOwn(languages, name)) return name as Language;
	return Object.hasOwn(aliases, name) ? aliases[name] : undefined;
}

export function codeLanguage(file?: string, platform?: string) {
	const path = file?.split(/[?#]/)[0];
	return languageId(/\.([\w]+)$/.exec(path ?? "")?.[1]) ?? languageId(platform) ?? "";
}

let highlighter: ReturnType<typeof createHighlighterCore> | undefined;
const loaded = new Map<Language, Promise<void>>();

export async function highlightCode(code: string, language: string, theme: CodeColorTheme) {
	const lang = languageId(language);
	if (!lang) return null;
	highlighter ??= createHighlighterCore({
		themes: [import("shiki/themes/github-dark.mjs"), import("shiki/themes/github-light.mjs")],
		langs: [],
		engine: createJavaScriptRegexEngine({ forgiving: true }),
	});
	const renderer = await highlighter;
	if (!loaded.has(lang)) {
		loaded.set(lang, renderer.loadLanguage(languages[lang]).catch((error: unknown) => {
			loaded.delete(lang);
			throw error;
		}));
	}
	await loaded.get(lang);
	return renderer.codeToTokens(code, { lang, theme }).tokens;
}
