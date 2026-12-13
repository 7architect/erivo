type Example = { language: string; install: string; code: string };

export const platforms = {
	javascript: "JavaScript",
	typescript: "TypeScript",
	react: "React",
	node: "Node.js",
	python: "Python",
	go: "Go",
	java: "Java",
	dotnet: ".NET",
	php: "PHP",
	ruby: "Ruby",
	rust: "Rust",
	android: "Android",
	ios: "iOS",
};

export type Platform = keyof typeof platforms;

export function sdkExample(platform: Platform, dsn: string, marker: string): Example {
	const url = JSON.stringify(dsn);
	switch (platform) {
		case "python":
			return {
				language: "python",
				install: "python -m pip install sentry-sdk",
				code: `import sentry_sdk

sentry_sdk.init(dsn=${url})
sentry_sdk.capture_message("${marker}")
sentry_sdk.flush(timeout=5)`,
			};
		case "go":
			return {
				language: "go",
				install: "go get github.com/getsentry/sentry-go",
				code: `package main

import (
    "time"
    "github.com/getsentry/sentry-go"
)

func main() {
    err := sentry.Init(sentry.ClientOptions{Dsn: ${url}})
    if err != nil { panic(err) }
    sentry.CaptureMessage("${marker}")
    sentry.Flush(5 * time.Second)
}`,
			};
		case "php":
			return {
				language: "php",
				install: "composer require sentry/sentry",
				code: `<?php
require 'vendor/autoload.php';
\\Sentry\\init(['dsn' => ${url}]);
\\Sentry\\captureMessage('${marker}');`,
			};
		case "dotnet":
			return {
				language: "csharp",
				install: "dotnet add package Sentry",
				code: `using Sentry;

using var sdk = SentrySdk.Init(${url});
SentrySdk.CaptureMessage("${marker}");
await SentrySdk.FlushAsync(TimeSpan.FromSeconds(5));`,
			};
		case "java":
			return {
				language: "java",
				install: 'implementation("io.sentry:sentry:8.14.0")',
				code: `import io.sentry.Sentry;

class Main {
    public static void main(String[] args) {
        Sentry.init(options -> options.setDsn(${url}));
        Sentry.captureMessage("${marker}");
        Sentry.close();
    }
}`,
			};
		case "android":
			return {
				language: "kotlin",
				install: 'implementation("io.sentry:sentry-android:8.14.0")',
				code: `import io.sentry.Sentry
import io.sentry.android.core.SentryAndroid

fun testErivo(context: android.content.Context) {
    SentryAndroid.init(context) { it.dsn = ${url} }
    Sentry.captureMessage("${marker}")
}`,
			};
		case "ios":
			return {
				language: "swift",
				install: 'pod "Sentry"',
				code: `import Sentry

SentrySDK.start { options in options.dsn = ${url} }
SentrySDK.capture(message: "${marker}")`,
			};
		case "ruby":
			return {
				language: "ruby",
				install: "gem install sentry-ruby",
				code: `require "sentry-ruby"

Sentry.init { |config| config.dsn = ${url} }
Sentry.capture_message("${marker}")
Sentry.close`,
			};
		case "rust":
			return {
				language: "rust",
				install: "cargo add sentry",
				code: `fn main() {
    let _guard = sentry::init(${url});
    sentry::capture_message("${marker}", sentry::Level::Info);
}`,
			};
		default: {
			const sdk = platform === "node" || platform === "react" ? platform : "browser";
			return {
				language: platform === "typescript" ? "typescript" : "javascript",
				install: `npm install @sentry/${sdk}`,
				code: `import * as Sentry from "@sentry/${sdk}";

Sentry.init({ dsn: ${url} });
Sentry.captureMessage("${marker}");${sdk === "node" ? "\nawait Sentry.flush(5000);" : ""}`,
			};
		}
	}
}
