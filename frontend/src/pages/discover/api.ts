import type { paths } from "@/shared/api/schema";

export const execute = "/api/0/projects/{org}/{project}/discover/query/";
export const presets = "/api/0/projects/{org}/{project}/discover/saved-queries/";
export const preset = "/api/0/projects/{org}/{project}/discover/saved-queries/{query_id}/";

type Operation = paths[typeof execute]["post"];
export type Scope = Operation["parameters"]["path"];
export type Query = Operation["requestBody"]["content"]["application/json"];
export type Results = Operation["responses"][200]["content"]["application/json"];
export type Saved = paths[typeof preset]["get"]["responses"][200]["content"]["application/json"];
export type Dataset = Query["dataset"];
export type Filter = NonNullable<Query["filter"]>;
export type Measure = NonNullable<Query["aggregates"]>[number];
export type Window = Exclude<Query["compare"], "previous" | null | undefined>;
