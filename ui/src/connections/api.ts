/** Typed client for the FastAPI `/connections` routes. Errors are the forms client's `ApiError`. */
import { toError } from "../forms/api";
import type { FormsClientOptions } from "../forms/api";
import type {
  BackfillRange,
  Connection,
  ConnectionCreate,
  ConnectionRun,
  ConnectionsMe,
  ConnectionTest,
  ConnectionTestResult,
  ConnectionUpdate,
  Dhis2Stream,
} from "./types";

export function createConnectionsClient(options: FormsClientOptions = {}) {
  const base = (options.baseUrl ?? "").replace(/\/$/, "");
  const doFetch = options.fetch ?? ((input, init) => fetch(input, init));

  async function json<T>(path: string, method = "GET", body?: unknown): Promise<T> {
    const headers = new Headers();
    const token = await options.getToken?.();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const init: RequestInit = { method, headers };
    if (body !== undefined) {
      init.body = JSON.stringify(body);
      headers.set("Content-Type", "application/json");
    }
    const response = await doFetch(`${base}${path}`, init);
    if (!response.ok) throw await toError(response);
    return (response.status === 204 ? undefined : await response.json()) as T;
  }

  const one = (id: string) => `/connections/${encodeURIComponent(id)}`;

  return {
    getMe: () => json<ConnectionsMe>("/connections/me"),
    list: () => json<Connection[]>("/connections"),
    get: (id: string) => json<Connection>(one(id)),
    create: (body: ConnectionCreate) => json<Connection>("/connections", "POST", body),
    update: (id: string, body: ConnectionUpdate) => json<Connection>(one(id), "PATCH", body),
    remove: (id: string) => json<void>(one(id), "DELETE"),
    start: (id: string) => json<Connection>(`${one(id)}/start`, "POST"),
    stop: (id: string) => json<Connection>(`${one(id)}/stop`, "POST"),
    /** DHIS2: `stream` picks what to sync (default data). */
    runNow: (id: string, stream?: Dhis2Stream) =>
      json<{ workflow_id: string }>(`${one(id)}/run${stream ? `?stream=${stream}` : ""}`, "POST"),
    /** DHIS2: reload a period range of one stream. */
    backfill: (id: string, body: BackfillRange) => json<{ workflow_id: string }>(`${one(id)}/backfill`, "POST", body),
    runs: (id: string) => json<ConnectionRun[]>(`${one(id)}/runs`),
    /** Rebuild the connection's Typesense search documents from ClickHouse. */
    reindex: (id: string) => json<{ documents: number }>(`${one(id)}/reindex`, "POST"),
    /** Fetch the first page; with `id`, anything omitted (the secret too) comes from the saved connection. */
    test: (body: ConnectionTest, id?: string) =>
      json<ConnectionTestResult>(id ? `${one(id)}/test` : "/connections/test", "POST", body),
  };
}

export type ConnectionsClient = ReturnType<typeof createConnectionsClient>;
