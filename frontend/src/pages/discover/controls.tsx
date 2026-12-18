import { useTranslation } from "react-i18next";
import { CloseCircleIcon } from "@solar-icons/react/linear/close-circle";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import type { Dataset } from "./api";
import { fields, numeric } from "./query";

export function Choice<T extends string>({ label, value, options, onChange, literal = false }: {
	label: string;
	value: T;
	options: readonly T[];
	onChange: (value: T) => void;
	literal?: boolean;
}) {
	const { t } = useTranslation();
	return <NativeSelect className="w-full min-w-0" aria-label={label} value={value} onChange={(event) => {
		const next = options.find((option) => option === event.target.value);
		if (next !== undefined) onChange(next);
	}}>
		{options.map((option) => <NativeSelectOption value={option} key={option}>
			{literal && option ? option : t("discover." + (option || "all"))}
		</NativeSelectOption>)}
	</NativeSelect>;
}

export function FieldChoice({ dataset, value, onChange, numbersOnly, optional }: {
	dataset: Dataset;
	value: string;
	onChange: (field: string) => void;
	numbersOnly?: boolean;
	optional?: boolean;
}) {
	const { t } = useTranslation();
	const prefix = dataset === "metrics" || dataset === "logs" ? "attr." : "tag.";
	const dynamic = value.startsWith(prefix);
	const options = [...fields[dataset], "timestamp", "received_at", "id", "time.hour", "time.day", prefix];
	if (optional) options.unshift("");
	return <div className="flex min-w-0 flex-1 flex-wrap gap-1 *:flex-1">
		<Choice label={t("discover.field")} literal value={dynamic ? prefix : value} options={numbersOnly ? options.filter((field) => numeric(dataset, field)) : options} onChange={onChange} />
		{dynamic && <Input className="min-w-24" aria-label={t("discover.key")} placeholder={t("discover.key")} maxLength={128 - prefix.length} value={value.slice(prefix.length)} onChange={(event) => onChange(prefix + event.target.value)} />}
	</div>;
}

export function Remove({ onClick }: { onClick: () => void }) {
	const { t } = useTranslation();
	return <Button size="icon" variant="ghost" className="text-muted-foreground" aria-label={t("discover.remove")} onClick={onClick}><CloseCircleIcon /></Button>;
}
