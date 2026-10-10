/** Typed client for the FastAPI `/bi` routes. Errors are the forms client's `ApiError`. */
import { toError } from "../forms/api";
import type { FormsClientOptions } from "../forms/api";
import type { BiMe, Dashboard, DashboardUpdate, EmbedInfo, SsoStart, SsoUrl, SyncResult } from "./types";

export function createBiClient(options: FormsClientOptions = {}) {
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

  const one = (id: string) => `/bi/dashboards/${encodeURIComponent(id)}`;

  return {
    getMe: () => json<BiMe>("/bi/me"),
    /** `all`: hidden dashboards too (BI setup). */
    list: (all = false) => json<Dashboard[]>(`/bi/dashboards${all ? "?all=true" : ""}`),
    sync: () => json<SyncResult>("/bi/dashboards/sync", "POST", {}),
    update: (id: string, body: DashboardUpdate) => json<Dashboard>(one(id), "PATCH", body),
    remove: (id: string) => json<void>(one(id), "DELETE"),
    /** A fresh guest token; called again whenever the embedded dashboard needs one. */
    embed: (slug: string) => json<EmbedInfo>(`${one(slug)}/embed`, "POST"),
    /** A one-time link that signs the caller in to Superset. */
    startSso: (body: SsoStart = {}) => json<SsoUrl>("/bi/sso", "POST", body),
  };
}

export type BiClient = ReturnType<typeof createBiClient>;
