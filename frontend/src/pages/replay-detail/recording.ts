import type Player from "rrweb-player";
import type { ReplaySegment } from "@/entities/replay";
import { asRecord } from "@/shared/lib/records";

export type RecordingEvent = ConstructorParameters<typeof Player>[0]["props"]["events"][number];

// The API sanitizes the DOM on read. Only pass supported playback events to rrweb.
function isRecordingEvent(value: unknown): value is RecordingEvent {
	const event = asRecord(value);
	const data = asRecord(event?.data);
	if (!data || typeof event?.timestamp !== "number" || !Number.isFinite(event.timestamp)) return false;
	switch (event.type) {
		case 0:
		case 1: return true;
		case 2: return asRecord(data.node)?.type === 0 && !!asRecord(data.initialOffset);
		case 3:
			if (data.source === 0) return [data.adds, data.removes, data.texts, data.attributes].every(Array.isArray);
			if (data.source === 1 || data.source === 6 || data.source === 12) return Array.isArray(data.positions) && data.positions.length > 0;
			if (data.source !== 4) return data.source === 2 || data.source === 3 || data.source === 5;
			break;
		case 4: break;
		default: return false;
	}
	return typeof data.width === "number" && data.width > 0 && data.width <= 16384
		&& typeof data.height === "number" && data.height > 0 && data.height <= 16384;
}

export function recording(segments: ReplaySegment[]) {
	const events: RecordingEvent[] = [];
	const traces = new Set<string>();
	const errors = new Set<string>();
	for (const { kind, payload } of segments) {
		if (kind === "recording" && Array.isArray(payload.events)) {
			for (const event of payload.events) if (isRecordingEvent(event)) events.push(event);
		}
		if (kind !== "event") continue;
		for (const [ids, target] of [[payload.trace_ids, traces], [payload.error_ids, errors]] as const) {
			if (!Array.isArray(ids)) continue;
			for (const id of ids) if (typeof id === "string" && /^[a-f\d]{32}$/i.test(id)) target.add(id);
		}
	}
	events.sort((a, b) => a.timestamp - b.timestamp);
	const snapshot = events.find(event => event.type === 2);
	const duration = events.length ? events[events.length - 1].timestamp - events[0].timestamp : 0;
	return { events, snapshot, duration, traces: [...traces], errors: [...errors] };
}
