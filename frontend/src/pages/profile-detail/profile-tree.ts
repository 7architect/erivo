import type { FlameNode } from "@/components/overtrue/flame-graph";
import { asRecord } from "@/shared/lib/records";

type Call = { node: FlameNode; children: Map<number, Call>; self: number };
type Hotspot = { id: number; self: number; total: number; path: Call[] };

function index(value: unknown) {
	if (typeof value === "string" && /^\d+$/.test(value)) value = Number(value);
	return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : -1;
}

export function profileTree(payload: unknown, name: string, thread: string) {
	const raw = asRecord(payload);
	const profile = asRecord(raw?.profile) ?? raw;
	if (!Array.isArray(profile?.frames) || !Array.isArray(profile.stacks) || !Array.isArray(profile.samples)) return null;
	const { frames, stacks, samples } = profile;
	const threads = new Set<string>();
	const counts = new Map<number, number>();
	let first = Infinity;
	let last = -Infinity;
	let skipped = 0;
	for (const item of samples) {
		const sample = asRecord(item);
		const tid = sample?.thread_id;
		const key = typeof tid === "string" || typeof tid === "number" ? String(tid) : "";
		if (key) threads.add(key);
		if (thread && thread !== key) continue;
		const id = index(sample?.stack_id);
		counts.set(id, (counts.get(id) ?? 0) + 1);
		const ns = index(sample?.elapsed_since_start_ns);
		const time = ns >= 0 ? ns / 1e6 : typeof sample?.timestamp === "number" ? sample.timestamp * 1000 : NaN;
		if (Number.isFinite(time)) {
			first = Math.min(first, time);
			last = Math.max(last, time);
		}
	}

	const root: Call = { node: { name, value: 0 }, children: new Map(), self: 0 };
	const functions = new Map<number, Hotspot>();
	let nextId = 0;
	for (const [stackId, count] of counts) {
		const stack: unknown = stacks[stackId];
		if (!Array.isArray(stack) || !stack.length || stack.length > 256 || stack.some(id => !asRecord(frames[index(id)]))) {
			skipped += count;
			continue;
		}
		// SDK stacks start at the leaf. Count recursive frames only once per stack in the summary.
		const seen = new Set<number>();
		const path: Call[] = [];
		let parent = root;
		root.node.value += count;
		for (let i = stack.length - 1; i >= 0; i--) {
			const id = index(stack[i]);
			let child = parent.children.get(id);
			if (!child) {
				const frame = asRecord(frames[id])!;
				const label = [frame.function, frame.name, frame.instruction_addr, frame.filename].find(v => typeof v === "string" && v);
				const node: FlameNode = { id: `frame-${nextId++}`, name: typeof label === "string" ? label : `#${id}`, value: 0, meta: frame };
				child = { node, children: new Map(), self: 0 };
				parent.children.set(id, child);
				(parent.node.children ??= []).push(node);
			}
			child.node.value += count;
			path.push(child);
			const fn = functions.get(id) ?? { id, self: 0, total: 0, path: [] };
			if (!seen.has(id)) fn.total += count;
			seen.add(id);
			if (i === 0) {
				child.self += count;
				fn.self += count;
				if (child.self > (fn.path.at(-1)?.self ?? 0)) fn.path = path;
			}
			functions.set(id, fn);
			parent = child;
		}
	}
	const hotspots = [...functions.values()].filter(fn => fn.self).sort((a, b) => b.self - a.self).slice(0, 10);
	return { root: root.node, hotspots, threads: [...threads], skipped, duration: last > first ? last - first : null };
}
