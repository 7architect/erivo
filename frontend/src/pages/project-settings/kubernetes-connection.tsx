import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import { StatusBadge, type Tone } from "@/components/status-badge";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { Button } from "@/shared/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Skeleton } from "@/shared/ui/skeleton";
import { Spinner } from "@/shared/ui/spinner";
import { autoFixSettingsKey, isAutoFixHistory } from "./autofix-queries";
import {
	connectionReason,
	readConfig,
	responseReason,
	validConfigSize,
	validNamespace,
} from "./kubernetes-form";

const endpoint = "/api/0/projects/{org}/{project}/autofix/kubernetes/";
type Connection = components["schemas"]["KubernetesOut"];
type ProjectPath = { org: string; project: string };
const tones: Record<Connection["status"], Tone> = {
	unconfigured: "neutral",
	checking: "info",
	ready: "success",
	failed: "danger",
};

export function KubernetesConnection(path: ProjectPath) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const settingsKey = autoFixSettingsKey(path.org, path.project);
	const queryKey = [...settingsKey, "kubernetes"];
	const query = useQuery({
		queryKey,
		queryFn: async ({ signal }) => {
			const { data, error } = await apiClient.GET(endpoint, { params: { path }, signal });
			if (!data) throw new Error(responseReason(error));
			return data;
		},
		refetchInterval: q => (q.state.data?.status === "checking" ? 3000 : false),
		retry: false,
	});
	const onConnected = async (result: Connection) => {
		await client.cancelQueries({ queryKey });
		client.setQueryData(queryKey, result);
		void client.invalidateQueries({ queryKey: settingsKey, exact: true });
		void client.invalidateQueries({ predicate: isAutoFixHistory });
	};
	const data = query.data;
	const checking = data?.status === "checking" && !query.error;
	return (
		<section aria-labelledby="af-cluster" className="min-w-0 space-y-3 border-t pt-4">
			<div className="flex flex-wrap items-center justify-between gap-2">
				<h3 id="af-cluster" className="flex items-center gap-2 text-sm font-medium">
					{/* kubernetes/kubernetes · logo/logo.svg */}
					<img src="/brand/integrations/kubernetes.svg" className="size-5" alt="" />
					{t("autofix.cluster.title")}
				</h3>
				<div role="status" className="flex items-center gap-2">
					{checking && <Spinner aria-hidden />}
					{data && !query.error && (
						<StatusBadge tone={tones[data.status]}>
							{t(`autofix.cluster.status.${data.status}`)}
						</StatusBadge>
					)}
				</div>
			</div>
			{query.isPending && <Skeleton className="h-12" />}
			{query.error && (
				<>
					<ErrorAlert
						error={t(`autofix.cluster.reason.${connectionReason(query.error.message)}`)}
					/>
					<Button variant="outline" size="sm" onClick={() => query.refetch()}>
						{t("common.retry")}
					</Button>
				</>
			)}
			{data && !query.error && (
				<>
					<ConnectionDetails data={data} />
					{data.status === "failed" && (
						<ErrorAlert error={t(`autofix.cluster.reason.${connectionReason(data.reason)}`)} />
					)}
					{data.can_manage && !checking && (
						<ConnectForm key={data.namespace} path={path} data={data} onConnected={onConnected} />
					)}
				</>
			)}
		</section>
	);
}

function ConnectionDetails({ data }: { data: Connection }) {
	const { t } = useTranslation();
	if (data.status === "unconfigured") return null;
	const details = [
		{ label: t("autofix.cluster.namespace"), value: data.namespace },
		{ label: t("autofix.cluster.account"), value: data.service_account },
	];
	return (
		<dl className="flex flex-wrap gap-x-6 gap-y-2 text-sm wrap-anywhere">
			{details.map(
				({ label, value }) =>
					value && (
						<div key={label}>
							<dt className="text-muted-foreground">{label}</dt>
							<dd>
								<code>{value}</code>
							</dd>
						</div>
					),
			)}
		</dl>
	);
}

function ConnectForm({
	path,
	data,
	onConnected,
}: {
	path: ProjectPath;
	data: Connection;
	onConnected: (result: Connection) => Promise<void>;
}) {
	const { t } = useTranslation();
	const input = useRef<HTMLInputElement>(null);
	const [namespace, setNamespace] = useState(data.namespace || "erivo-autofix");
	const [selected, setSelected] = useState(false);
	const [invalidSize, setInvalidSize] = useState(false);
	const connect = useMutation({
		gcTime: 0,
		retry: false,
		networkMode: "always",
		// Never pass a File or the config as mutation variables. Only the status may be cached.
		mutationFn: async () => {
			const file = input.current?.files?.[0];
			if (input.current) input.current.value = "";
			setSelected(false);
			const kubeconfig = file && (await readConfig(file));
			if (!kubeconfig) throw new Error("invalid_kubeconfig");
			const result = await apiClient
				.PUT(endpoint, {
					params: { path },
					body: { kubeconfig, namespace },
				})
				.catch(() => null);
			if (!result?.data)
				throw new Error(result ? responseReason(result.error) : "kubernetes_unavailable");
			return result.data;
		},
		onSuccess: onConnected,
	});
	const invalid = !validNamespace(namespace);
	const disabled = !selected || invalid || connect.isPending;
	return (
		<form
			className="space-y-3"
			onSubmit={event => {
				event.preventDefault();
				if (!disabled) connect.mutate();
			}}
		>
			<fieldset className="grid min-w-0 gap-3 sm:grid-cols-2" disabled={connect.isPending}>
				<Field className="min-w-0">
					<FieldLabel htmlFor="af-kubeconfig">{t("autofix.cluster.file")}</FieldLabel>
					<Input
						id="af-kubeconfig"
						type="file"
						required
						autoComplete="off"
						ref={input}
						accept=".yaml,.yml,.json,.kubeconfig,application/json,application/yaml,text/yaml"
						aria-describedby="af-file-help"
						aria-invalid={invalidSize}
						onChange={event => {
							connect.reset();
							const file = event.target.files?.[0];
							const invalid = Boolean(file && !validConfigSize(file.size));
							if (invalid) event.target.value = "";
							setInvalidSize(invalid);
							setSelected(Boolean(file && !invalid));
						}}
					/>
					<FieldDescription id="af-file-help">{t("autofix.cluster.format")}</FieldDescription>
				</Field>
				<Field className="min-w-0">
					<FieldLabel htmlFor="af-namespace">{t("autofix.cluster.namespace")}</FieldLabel>
					<Input
						id="af-namespace"
						autoComplete="off"
						maxLength={63}
						required
						value={namespace}
						aria-invalid={invalid}
						onChange={event => setNamespace(event.target.value)}
					/>
					<FieldDescription>{t("autofix.cluster.dedicated")}</FieldDescription>
				</Field>
			</fieldset>
			<ErrorAlert error={invalid && t("autofix.cluster.reason.kubernetes_invalid_namespace")} />
			<ErrorAlert error={invalidSize && t("autofix.cluster.invalidSize")} />
			<ErrorAlert
				error={
					connect.error && t(`autofix.cluster.reason.${connectionReason(connect.error.message)}`)
				}
			/>
			<FieldDescription>{t("autofix.cluster.warning")}</FieldDescription>
			<div className="flex justify-end">
				<Button variant="outline" type="submit" disabled={disabled}>
					{connect.isPending && <Spinner aria-hidden />}
					{t(
						connect.isPending
							? "autofix.cluster.status.checking"
							: data.status === "unconfigured"
								? "autofix.cluster.connect"
								: "autofix.cluster.reconnect",
					)}
				</Button>
			</div>
		</form>
	);
}
