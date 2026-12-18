// Typed access to the JSON API. The types come from the API's OpenAPI schema (npm run types).
import { useQuery, useQueryClient, type UseQueryOptions } from "@tanstack/react-query";
import { useEffect } from "react";
import type { components } from "./api-types";

type S = components["schemas"];
export type Info = S["Info"];
export type WorkflowSummary = S["WorkflowSummary"];
export type WorkflowDetail = S["WorkflowDetail"];
export type WorkflowIn = S["WorkflowIn"];
export type ActivityIn = S["ActivityIn"];
export type FieldIn = S["FieldIn"];
export type SpecCheck = S["SpecCheck"];
export type ExecutionSummary = S["ExecutionSummary"];
export type ExecutionDetail = S["ExecutionDetail"];
export type ActivityState = S["ActivityState"];
export type RelationState = S["RelationState"];
export type Attempt = S["AttemptOut"];
export type RelationPage = S["RelationPage"];
export type ActivationDetail = S["ActivationDetail"];
export type FileContent = S["FileContent"];
export type TupleOut = S["TupleOut"];
export type LineageStep = S["LineageStep"];
export type TableOut = S["TableOut"];
export type QueryOut = S["QueryOut"];
export type Comparison = S["Comparison"];
export type RunIn = S["RunIn"];
export type RunOut = S["RunOut"];
export type Cell = number | string | boolean | null;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const detail = (await response.json()).detail;
      message = typeof detail === "string" ? detail : JSON.stringify(detail);
    } catch {
      // not JSON: keep the status line
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

export const get = <T>(path: string) => call<T>("GET", path);
export const post = <T>(path: string, body: unknown) => call<T>("POST", path, body);
export const put = <T>(path: string, body: unknown) => call<T>("PUT", path, body);

export function query(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(name, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

const w = (wid: string) => `/api/workflows/${encodeURIComponent(wid)}`;
const e = (wid: string, eid: number) => `${w(wid)}/executions/${eid}`;
export const paths = {
  info: "/api/info",
  workflows: "/api/workflows",
  workflow: w,
  executions: (wid: string) => `${w(wid)}/executions`,
  execution: e,
  attempts: (wid: string, eid: number) => `${e(wid, eid)}/attempts`,
  relation: (wid: string, eid: number, name: string) => `${e(wid, eid)}/relations/${encodeURIComponent(name)}`,
  lineage: (wid: string, eid: number, name: string, key: number) =>
    `${e(wid, eid)}/relations/${encodeURIComponent(name)}/lineage?key=${key}`,
  activation: (wid: string, eid: number, taskid: number) => `${e(wid, eid)}/activations/${taskid}`,
  file: (wid: string, eid: number, taskid: number, path: string) =>
    `${e(wid, eid)}/activations/${taskid}/file${query({ path })}`,
  events: (wid: string, eid: number) => `${e(wid, eid)}/events`,
  compare: (wid: string, a: number, b: number) => `${w(wid)}/compare${query({ a, b })}`,
  tables: (wid: string) => `${w(wid)}/tables`,
  sql: (wid: string) => `${w(wid)}/query`,
  check: (wid: string) => `${w(wid)}/check`,
  checkNew: "/api/check",
  runs: "/api/runs",
  startRun: (wid: string) => `${w(wid)}/runs`,
  run: (id: number) => `/api/runs/${id}`,
  stopRun: (id: number) => `/api/runs/${id}/stop`,
};

export function useGet<T>(path: string | null, options: Partial<UseQueryOptions<T>> = {}) {
  return useQuery<T>({
    queryKey: [path],
    queryFn: () => get<T>(path as string),
    enabled: path !== null,
    ...options,
  });
}

/** Refetch what an execution's pages show whenever the server says it made progress. */
export function useLiveExecution(wid: string, eid: number, live: boolean) {
  const client = useQueryClient();
  useEffect(() => {
    if (!live || typeof EventSource === "undefined") return;
    const source = new EventSource(paths.events(wid, eid));
    source.addEventListener("change", () => {
      client.invalidateQueries({
        predicate: (q) => {
          const key = String(q.queryKey[0] ?? "");
          return key.startsWith(paths.execution(wid, eid)) || key.startsWith(paths.executions(wid)) || key === paths.runs;
        },
      });
    });
    return () => source.close();
  }, [client, wid, eid, live]);
}
