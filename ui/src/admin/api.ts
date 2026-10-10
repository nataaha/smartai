/** Typed client for the FastAPI `/auth/admin` routes. Errors are the forms client's `ApiError`. */
import { toError } from "../forms/api";
import type { FormsClientOptions } from "../forms/api";
import type {
  AdminMe,
  AdminUser,
  Group,
  GroupInput,
  Overview,
  Permission,
  PermissionInput,
  ProvisionRequest,
  ProvisionResult,
  ResourceEntry,
  Role,
  RoleInput,
  UserAccess,
  UserCreate,
  UserList,
  UserQuery,
  UserUpdate,
} from "./types";

export function createAdminClient(options: FormsClientOptions & { organization?: () => string | undefined } = {}) {
  const base = (options.baseUrl ?? "").replace(/\/$/, "");
  const doFetch = options.fetch ?? ((input, init) => fetch(input, init));

  async function json<T>(path: string, method = "GET", body?: unknown, params: Record<string, string | number | undefined> = {}): Promise<T> {
    const headers = new Headers();
    const token = await options.getToken?.();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const init: RequestInit = { method, headers };
    if (body !== undefined) {
      init.body = JSON.stringify(body);
      headers.set("Content-Type", "application/json");
    }
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries({ ...params, organization: options.organization?.() })) {
      if (value !== undefined && value !== "") query.set(key, String(value));
    }
    const response = await doFetch(`${base}/auth${path}${query.size ? `?${query}` : ""}`, init);
    if (!response.ok) throw await toError(response);
    return (response.status === 204 ? undefined : await response.json()) as T;
  }

  const crud = <T, TIn>(area: string) => {
    const one = (name: string) => `/admin/${area}/${encodeURIComponent(name)}`;
    return {
      list: () => json<T[]>(`/admin/${area}`),
      get: (name: string) => json<T>(one(name)),
      create: (body: TIn) => json<T>(`/admin/${area}`, "POST", body),
      update: (name: string, body: TIn) => json<T>(one(name), "PATCH", body),
      remove: (name: string) => json<void>(one(name), "DELETE"),
    };
  };

  return {
    me: () => json<AdminMe>("/admin/me"),
    overview: () => json<Overview>("/admin/overview"),
    users: {
      list: (query: UserQuery = {}) => json<UserList>("/admin/users", "GET", undefined, query),
      get: (name: string) => json<AdminUser>(`/admin/users/${encodeURIComponent(name)}`),
      create: (body: UserCreate) => json<AdminUser>("/admin/users", "POST", body),
      update: (name: string, body: UserUpdate) => json<AdminUser>(`/admin/users/${encodeURIComponent(name)}`, "PATCH", body),
      remove: (name: string) => json<void>(`/admin/users/${encodeURIComponent(name)}`, "DELETE"),
      access: (name: string) => json<UserAccess>(`/admin/users/${encodeURIComponent(name)}/access`),
    },
    roles: crud<Role, RoleInput>("roles"),
    groups: crud<Group, GroupInput>("groups"),
    permissions: crud<Permission, PermissionInput>("permissions"),
    resources: () => json<ResourceEntry[]>("/admin/resources"),
    provision: (body: ProvisionRequest) => json<ProvisionResult>("/admin/resources/provision", "POST", body),
    bootstrap: () => json<ProvisionResult>("/admin/bootstrap", "POST"),
  };
}

export type AdminClient = ReturnType<typeof createAdminClient>;
