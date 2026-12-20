import { EventSourceParserStream } from "eventsource-parser/stream";
import { apiBaseUrl } from "@/shared/api/client";
import { getToken } from "@/shared/api/token";

export type StreamEvent = { event: string; data: string };

export type EventStreamHandlers = {
	onOpen?: () => void;
	onEvent: (event: StreamEvent) => void;
};

export async function openEventStream(
	path: string,
	{ onOpen, onEvent }: EventStreamHandlers,
	signal: AbortSignal
) {
	const token = getToken();
	const response = await fetch(`${apiBaseUrl}${path}`, {
		headers: {
			Accept: "text/event-stream",
			...(token ? { Authorization: `Bearer ${token}` } : {}),
		},
		signal,
	});
	if (!response.ok || !response.body) {
		throw new Error(`Stream failed with status ${response.status}`);
	}
	onOpen?.();

	const reader = response.body
		.pipeThrough(new TextDecoderStream())
		.pipeThrough(new EventSourceParserStream())
		.getReader();
	try {
		while (true) {
			const { value, done } = await reader.read();
			if (done) return;
			onEvent({ event: value.event || "message", data: value.data });
		}
	} finally {
		await reader.cancel().catch(() => undefined);
		reader.releaseLock();
	}
}
