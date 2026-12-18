import { useEffect, useMemo, useRef, useState } from "react";
import Player from "rrweb-player";
import "rrweb-player/dist/style.css";
import { useTranslation } from "react-i18next";
import { EmptyState } from "@/components/empty-state";
import { asRecord } from "@/shared/lib/records";
import { Button } from "@/shared/ui/button";
import { Card, CardContent } from "@/shared/ui/card";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Slider } from "@/shared/ui/slider";
import type { RecordingEvent } from "./recording";

function clock(ms: number) {
	const seconds = Math.floor(ms / 1000);
	return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function action(event: RecordingEvent) {
	if (event.type === 2) return "replays.snapshot";
	if (event.type !== 3) return;
	if (event.data.source === 2 && event.data.type === 2) return "replays.click";
	if (event.data.source === 5) return "replays.input";
}

export default function ReplayPlayer({ events, duration, start }: { events: RecordingEvent[]; duration: number; start: number }) {
	const host = useRef<HTMLDivElement>(null);
	const player = useRef<Player | null>(null);
	const position = useRef(start);
	const { t } = useTranslation();
	const [failed, setFailed] = useState(false);
	const [playing, setPlaying] = useState(false);
	const [time, setTime] = useState(start);
	const [seeking, setSeeking] = useState<number>();
	const actions = useMemo(() => events.flatMap((event, i) => {
		const label = action(event);
		const offset = event.timestamp - events[0].timestamp;
		return label && offset >= start ? [<NativeSelectOption key={i} value={offset}>{clock(offset)} · {t(label)}</NativeSelectOption>] : [];
	}), [events, start, t]);

	useEffect(() => {
		const element = host.current;
		if (!element) return;
		const resize = new ResizeObserver(() => {
			element.style.transform = `scale(${element.clientWidth / 1024})`;
		});
		try {
			// Keep rrweb's script-free iframe sandbox; canvas replay would enable scripts.
			const instance = new Player({ target: element, props: {
				events: structuredClone(events), width: 1024, height: 576, autoPlay: false, skipInactive: true,
				showController: false, UNSAFE_replayCanvas: false, triggerFocus: false, showWarning: false,
			} });
			player.current = instance;
			// With no recorded viewport rrweb leaves the iframe hidden. Fit it to our stage.
			if (!events.some(event => event.type === 4)) {
				const frame = instance.getReplayer().iframe;
				frame.width = "1024";
				frame.height = "576";
				frame.style.display = "block";
				instance.triggerResize();
			}
			resize.observe(element);
			instance.addEventListener("ui-update-player-state", event => setPlaying(asRecord(event)?.payload === "playing"));
			instance.addEventListener("ui-update-current-time", event => {
				const ms = asRecord(event)?.payload;
				if (typeof ms !== "number" || !Number.isFinite(ms)) return;
				position.current = Math.min(duration, Math.max(0, ms));
				setTime(position.current === duration ? duration : Math.floor(position.current / 100) * 100);
			});
			instance.goto(Math.max(start, Math.min(position.current, duration)), false);
		} catch {
			setFailed(true);
		}
		return () => {
			resize.disconnect();
			const instance = player.current;
			player.current = null;
			if (instance) {
				instance.getReplayer().destroy();
				if ("$destroy" in instance && typeof instance.$destroy === "function") instance.$destroy();
			}
		};
	}, [events, duration, start]);

	if (failed) return <EmptyState title={t("replays.playbackError")} />;
	return (
		<Card className="pt-0">
			<div className="aspect-video w-full overflow-hidden bg-muted">
				<div ref={host} className="w-full origin-top-left [&_.rr-player]:shadow-none" />
			</div>
			<CardContent className="space-y-3">
				<Slider aria-label={t("replays.seek")} value={[seeking ?? time]} max={duration} step={1}
					onValueChange={([ms]) => setSeeking(ms)} onValueCommit={([ms]) => {
						player.current?.goto(ms, playing);
						setSeeking(undefined);
					}} />
				<div className="flex flex-wrap items-center gap-2">
					<Button size="sm" onClick={() => player.current?.toggle()}>{t(playing ? "replays.pause" : "replays.play")}</Button>
					<span className="mr-auto text-xs tabular-nums">{clock(seeking ?? time)} / {clock(duration)}</span>
					<NativeSelect size="sm" key={duration} defaultValue="1" aria-label={t("replays.speed")} onChange={event => player.current?.setSpeed(Number(event.target.value))}>
						{[1, 2, 4, 8].map(speed => <NativeSelectOption value={speed} key={speed}>{speed}×</NativeSelectOption>)}
					</NativeSelect>
					<NativeSelect size="sm" aria-label={t("replays.timeline")} value="" onChange={event => player.current?.goto(Number(event.target.value), false)}>
						<NativeSelectOption value="" disabled>{t("replays.timeline")}</NativeSelectOption>
						{actions}
					</NativeSelect>
				</div>
			</CardContent>
		</Card>
	);
}
