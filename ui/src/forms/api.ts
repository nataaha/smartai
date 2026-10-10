/** Typed client for the FastAPI `/forms` routes. */
import { getPath } from "./expressions";
import type {
  FieldErrors,
  FileRef,
  FormDefinition,
  Inbox,
  Me,
  FormValues,
  FormInstance,
  FormMode,
  FormConnection,
  FormSummary,
  InstanceList,
  LookupMode,
  LookupResult,
  Option,
  RuntimeForm,
  SampleBundle,
  SampleInstallResult,
  WorkflowStatus,
} from "./types";

export type FormsClientOptions = {
  /** API origin, e.g. `https://api.example.org`. Default: same origin. */
  baseUrl?: string;
  /** Bearer token for each request (Casdoor or mobile access token). */
  getToken?: () => string | null | undefined | Promise<string | null | undefined>;
  fetch?: typeof fetch;
};

export type LookupQuery = {
  resource?: string | null;
  q?: string;
  mode?: LookupMode;
  limit?: number;
  ids?: string[];
  parent?: string | null;
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** Field path -> messages, when the server rejected the form data (422). */
    readonly fieldErrors?: FieldErrors,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** The `ApiError` for a failed response (FastAPI `detail` in any of its shapes). */
export async function toError(response: Response): Promise<ApiError> {
  let detail: unknown;
  try {
    detail = (await response.json()).detail;
  } catch {
    detail = undefined;
  }
  if (typeof detail === "string") return new ApiError(response.status, detail);
  if (Array.isArray(detail)) {
    // FastAPI's own request validation errors.
    const message = detail.map((item) => item?.msg).filter(Boolean).join("; ");
    return new ApiError(response.status, message || response.statusText);
  }
  if (detail && typeof detail === "object") {
    const { message, error, errors } = detail as { message?: string; error?: string; errors?: FieldErrors };
    return new ApiError(response.status, message || error || response.statusText, errors);
  }
  return new ApiError(response.status, response.statusText || `Request failed (${response.status})`);
}

/** `parentId`: a new sub-form record of that instance. */
export type RuntimeParams = { mode?: FormMode; instanceId?: string; version?: number; parentId?: string };
export type InstanceQuery = { state?: string; mine?: boolean; limit?: number; offset?: number; parentId?: string };
export type TransitionBody = { comment?: string; data?: FormValues };

export function createFormsClient(options: FormsClientOptions = {}) {
  const base = (options.baseUrl ?? "").replace(/\/$/, "");
  const doFetch = options.fetch ?? ((input, init) => fetch(input, init));

  async function send(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    const token = await options.getToken?.();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const url = /^https?:\/\//.test(path) ? path : `${base}${path}`;
    const response = await doFetch(url, { ...init, headers });
    if (!response.ok) throw await toError(response);
    return response;
  }

  async function json<T>(path: string, method = "GET", body?: unknown): Promise<T> {
    const init: RequestInit = { method };
    if (body !== undefined) {
      init.body = JSON.stringify(body);
      init.headers = { "Content-Type": "application/json" };
    }
    return (await send(path, init)).json() as Promise<T>;
  }

  const form = (formId: string) => `/forms/${encodeURIComponent(formId)}`;
  const instance = (formId: string, instanceId: string) => `${form(formId)}/instances/${instanceId}`;

  return {
    listForms: () => json<FormSummary[]>("/forms"),

    /** The caller, their organisation and capabilities (drives the navigation). */
    getMe: () => json<Me>("/forms/me"),
    /** Instances waiting for the caller across every form: reviews, approvals, reopenings. */
    getInbox: (limit = 50) => json<Inbox>(`/forms/inbox?limit=${limit}`),
    /** What the caller started, across every form. */
    getMine(params: { state?: string; limit?: number } = {}) {
      const query = new URLSearchParams();
      if (params.state) query.set("state", params.state);
      if (params.limit) query.set("limit", String(params.limit));
      return json<Inbox>(`/forms/mine${query.size ? `?${query}` : ""}`);
    },

    getRuntime(formId: string, params: RuntimeParams = {}) {
      const query = new URLSearchParams();
      if (params.mode) query.set("mode", params.mode);
      if (params.instanceId) query.set("instance_id", params.instanceId);
      if (params.version) query.set("version", String(params.version));
      if (params.parentId) query.set("parent_id", params.parentId);
      const suffix = query.size ? `?${query}` : "";
      return json<RuntimeForm>(`${form(formId)}/runtime${suffix}`);
    },

    /** Instances of a form; with `parentId`, the sub-form records of that instance. */
    listInstances(formId: string, params: InstanceQuery = {}) {
      const query = new URLSearchParams();
      for (const [key, value] of Object.entries(params)) {
        if (value !== undefined) query.set(key === "parentId" ? "parent_id" : key, String(value));
      }
      return json<InstanceList>(`${form(formId)}/instances${query.size ? `?${query}` : ""}`);
    },

    getInstance: (formId: string, instanceId: string) => json<FormInstance>(instance(formId, instanceId)),
    createInstance: (formId: string, data: FormValues, parentId?: string) =>
      json<FormInstance>(`${form(formId)}/instances`, "POST", parentId ? { data, parentId } : { data }),
    /** Delete an instance while it is still editable. */
    async deleteInstance(formId: string, instanceId: string): Promise<void> {
      await send(instance(formId, instanceId), { method: "DELETE" });
    },
    updateInstance: (formId: string, instanceId: string, data: FormValues) =>
      json<FormInstance>(instance(formId, instanceId), "PATCH", { data }),
    submitInstance: (formId: string, instanceId: string, body: TransitionBody = {}) =>
      json<FormInstance>(`${instance(formId, instanceId)}/submit`, "POST", body),
    transition: (formId: string, instanceId: string, action: string, body: TransitionBody = {}) =>
      json<FormInstance>(`${instance(formId, instanceId)}/transitions/${encodeURIComponent(action)}`, "POST", body),
    getWorkflow: (formId: string, instanceId: string) =>
      json<WorkflowStatus>(`${instance(formId, instanceId)}/workflow`),

    /** The latest published definition — for its designers, the latest draft if none is published. */
    getForm: (formId: string, version?: number) =>
      json<FormDefinition>(`${form(formId)}${version ? `/versions/${version}` : ""}`),
    /** Create a definition as a draft, and publish a version (form designers). */
    createForm: (definition: unknown) => json<FormDefinition>("/forms", "POST", definition),
    /** Change the draft, or start the next version when the latest is published. */
    saveForm: (formId: string, definition: FormDefinition) => json<FormDefinition>(form(formId), "PUT", definition),
    publishForm: (formId: string, version: number) =>
      json<FormDefinition>(`${form(formId)}/versions/${version}/publish`, "POST"),

    listSamples: () => json<SampleBundle[]>("/forms/samples"),
    /** Create and publish a sample's forms for the caller's organisation (designers). */
    installSample: (name: string) => json<SampleInstallResult>(`/forms/samples/${encodeURIComponent(name)}`, "POST"),

    async uploadFiles(files: File[]): Promise<FileRef[]> {
      const body = new FormData();
      for (const file of files) body.append("files", file, file.name);
      return (await send("/forms/files", { method: "POST", body })).json();
    },

    /** The image bytes. `<img src>` cannot send the token, so images are shown from blobs. */
    async getFileBlob(fileId: string): Promise<Blob> {
      return (await send(`/forms/files/${fileId}/content`)).blob();
    },

    /** Connections form fields can look values up in (for the form builder). */
    listFormConnections: () => json<FormConnection[]>("/connections/lookups"),

    /** Options of a `connection` data source: a search (`q`), or the given `ids`. */
    lookup(connectionId: string, query: LookupQuery = {}): Promise<LookupResult> {
      const params = new URLSearchParams();
      for (const key of ["resource", "q", "mode", "parent"] as const) {
        const value = query[key];
        if (value) params.set(key, value);
      }
      if (query.limit) params.set("limit", String(query.limit));
      for (const id of query.ids ?? []) params.append("ids", id);
      const search = params.toString();
      return json<LookupResult>(`/connections/${encodeURIComponent(connectionId)}/lookup${search ? `?${search}` : ""}`);
    },

    /** Options of an `api` data source: an array, or `{data: [...]}` / `{items: [...]}`. */
    async fetchOptions(url: string, valueKey = "value", labelKey = "label"): Promise<Option[]> {
      const payload = await json<unknown>(url);
      const wrapped = payload as { data?: unknown; items?: unknown };
      const rows = Array.isArray(payload) ? payload : (wrapped?.data ?? wrapped?.items ?? []);
      if (!Array.isArray(rows)) return [];
      return rows.map((row) =>
        row !== null && typeof row === "object"
          ? { value: getPath(row, valueKey), label: String(getPath(row, labelKey) ?? getPath(row, valueKey) ?? "") }
          : { value: row, label: String(row) },
      );
    },
  };
}

export type FormsClient = ReturnType<typeof createFormsClient>;
