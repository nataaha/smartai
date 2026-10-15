/** Typed client for the FastAPI `/site` routes. Errors are the forms client's `ApiError`. */
import { toError } from "../forms/api";
import type { FormsClientOptions } from "../forms/api";
import type { SiteMe, SiteSettings } from "./types";

export function createSiteClient(options: FormsClientOptions = {}) {
  const base = (options.baseUrl ?? "").replace(/\/$/, "");
  const doFetch = options.fetch ?? ((input, init) => fetch(input, init));

  async function json<T>(path: string, method = "GET", body?: unknown, auth = true): Promise<T> {
    const headers = new Headers();
    const token = auth ? await options.getToken?.() : undefined;
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const init: RequestInit = { method, headers };
    if (body !== undefined) {
      init.body = JSON.stringify(body);
      headers.set("Content-Type", "application/json");
    }
    const response = await doFetch(`${base}${path}`, init);
    if (!response.ok) throw await toError(response);
    return (await response.json()) as T;
  }

  return {
    /** Public: read before sign-in, so no token is sent. */
    getSettings: () => json<SiteSettings>("/site/settings", "GET", undefined, false),
    getMe: () => json<SiteMe>("/site/me"),
    update: (body: SiteSettings) => json<SiteSettings>("/site/settings", "PUT", body),
  };
}

export type SiteClient = ReturnType<typeof createSiteClient>;
