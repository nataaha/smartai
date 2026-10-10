/**
 * The HTTP connection editor's form model: zod validation for UX (the server validates
 * again) and conversion between the editor's values and the API's `ConnectionSpec`.
 *
 * The editor keeps params/headers as rows and the POST body as JSON text, so they
 * are easy to edit; `toSpec` turns them back into what the API stores.
 */
import { z } from "zod";
import type { ConnectionCreate, ConnectionSpec, ConnectionUpdate, HttpConnection } from "./types";

/** ClickHouse column types a mapping may use — the server's `COLUMN_TYPES`. */
export const COLUMN_TYPES = [
  "String",
  "LowCardinality(String)",
  "Int32",
  "Int64",
  "UInt64",
  "Float64",
  "Bool",
  "Date",
  "DateTime64(3, 'UTC')",
  "UUID",
] as const;
export const NULLABLE_COLUMN_TYPES = COLUMN_TYPES.map((type) => `Nullable(${type})`);

const IDENTIFIER = /^[A-Za-z_][A-Za-z0-9_]{0,62}$/;
const optionalText = z.string().trim().optional().default("");
const pair = z.object({ key: z.string().trim(), value: z.string() });

const columnSchema = z.object({
  name: z
    .string()
    .trim()
    .regex(IDENTIFIER, "Letters, digits and _ only")
    .refine((name) => !name.startsWith("_"), "Must not start with _"),
  type: z.string(),
  path: optionalText,
});

export const connectionFormSchema = z
  .object({
    name: z.string().trim().min(1, "Give the connection a name"),
    description: optionalText,
    interval_minutes: z.coerce.number().int().min(1, "At least 1 minute"),
    usage: z.enum(["pull", "forms", "both"]),
    search_index: z.boolean(),
    active: z.boolean(),
    secret: optionalText,
    request: z.object({
      method: z.enum(["GET", "POST"]),
      url: z
        .string()
        .trim()
        .regex(/^https?:\/\/[^\s/]+/i, "An http:// or https:// URL"),
      params: z.array(pair),
      headers: z.array(pair),
      body: optionalText,
      timeout: z.coerce.number().min(0).max(600),
      verify_tls: z.boolean(),
    }),
    auth: z.object({
      type: z.enum(["none", "bearer", "basic", "api_key"]),
      username: optionalText,
      key_name: z.string().trim(),
      key_location: z.enum(["header", "query"]),
    }),
    response: z.object({ records_path: optionalText, record_key: optionalText, version_field: optionalText }),
    pagination: z.object({
      type: z.enum(["none", "page", "offset", "cursor", "next_link"]),
      page_param: z.string().trim(),
      offset_param: z.string().trim(),
      size_param: optionalText,
      page_size: z.coerce.number().int().min(1),
      start_page: z.coerce.number().int().min(0),
      cursor_path: optionalText,
      cursor_param: z.string().trim(),
      next_link_path: optionalText,
      max_pages: z.coerce.number().int().min(1),
    }),
    incremental: z.object({
      mode: z.enum(["none", "fetch_time", "record_field"]),
      param: optionalText,
      field: optionalText,
      format: z.string().trim().min(1),
      overlap_seconds: z.coerce.number().int().min(0),
      initial_value: optionalText,
    }),
    target: z.object({
      table: z.enum(["data", "metadata"]),
      resource: z
        .string()
        .trim()
        .regex(/^[A-Za-z0-9_.-]{1,63}$/, "Letters, digits, _, - and . only"),
      fields: z.object({
        name: optionalText,
        code: optionalText,
        parent: optionalText,
        item: optionalText,
        location: optionalText,
        period: optionalText,
        value: optionalText,
        occurred_at: optionalText,
      }),
    }),
    mapping_enabled: z.boolean(),
    mapping: z.object({
      table: z.string().trim(),
      columns: z.array(columnSchema),
    }),
    lookup_enabled: z.boolean(),
    lookup: z.object({
      url: optionalText,
      params: z.array(pair),
      search_param: optionalText,
      id_param: optionalText,
      limit_param: optionalText,
      records_path: optionalText,
      value_field: z.string().trim().min(1, "Which field holds the value?"),
      label_field: z.string().trim().min(1, "Which field holds the label?"),
    }),
    retry: z.object({
      attempts: z.coerce.number().int().min(1).max(10),
      wait_min: z.coerce.number().min(0),
      wait_max: z.coerce.number().min(0),
      max_run_attempts: z.coerce.number().int().min(1).max(20),
    }),
  })
  .superRefine((values, ctx) => {
    if (values.request.method === "POST" && values.request.body) {
      try {
        JSON.parse(values.request.body);
      } catch {
        ctx.addIssue({ code: "custom", path: ["request", "body"], message: "Not valid JSON" });
      }
    }
    if (values.auth.type === "basic" && !values.auth.username) {
      ctx.addIssue({ code: "custom", path: ["auth", "username"], message: "Basic authentication needs a username" });
    }
    if (values.auth.type === "api_key" && !values.auth.key_name) {
      ctx.addIssue({ code: "custom", path: ["auth", "key_name"], message: "Name the header or parameter" });
    }
    if (values.pagination.type === "cursor" && !values.pagination.cursor_path) {
      ctx.addIssue({ code: "custom", path: ["pagination", "cursor_path"], message: "Where is the next cursor?" });
    }
    if (values.incremental.mode === "record_field" && !values.incremental.field) {
      ctx.addIssue({ code: "custom", path: ["incremental", "field"], message: "Which record field?" });
    }
    if (values.mapping_enabled) {
      if (!IDENTIFIER.test(values.mapping.table)) {
        ctx.addIssue({ code: "custom", path: ["mapping", "table"], message: "Letters, digits and _ only" });
      }
      if (values.mapping.columns.length === 0) {
        ctx.addIssue({ code: "custom", path: ["mapping", "columns"], message: "Map at least one column" });
      }
      const names = values.mapping.columns.map((column) => column.name);
      names.forEach((name, index) => {
        if (names.indexOf(name) !== index) {
          ctx.addIssue({ code: "custom", path: ["mapping", "columns", index, "name"], message: "Duplicate column" });
        }
      });
    }
    if (values.lookup_enabled && values.lookup.url && !/^https?:\/\/[^\s/]+/i.test(values.lookup.url)) {
      ctx.addIssue({ code: "custom", path: ["lookup", "url"], message: "An http:// or https:// URL" });
    }
    if (values.usage === "forms" && !values.lookup_enabled) {
      ctx.addIssue({ code: "custom", path: ["usage"], message: "Forms only needs a live lookup request" });
    }
    if (values.search_index && (values.usage === "forms" || values.target.table !== "metadata")) {
      ctx.addIssue({
        code: "custom",
        path: ["search_index"],
        message: "Only pulled metadata (target: metadata) can be indexed",
      });
    }
  });

export type ConnectionFormValues = z.input<typeof connectionFormSchema>;
export type ConnectionFormOutput = z.output<typeof connectionFormSchema>;

const toPairs = (record: Record<string, string> = {}) => Object.entries(record).map(([key, value]) => ({ key, value }));
const fromPairs = (pairs: { key: string; value: string }[]) =>
  Object.fromEntries(pairs.filter((item) => item.key).map((item) => [item.key, item.value]));
const orNull = (text: string | undefined) => (text ? text : null);

export function defaultValues(): ConnectionFormValues {
  return {
    name: "",
    description: "",
    interval_minutes: 60,
    usage: "pull",
    search_index: false,
    active: true,
    secret: "",
    request: { method: "GET", url: "", params: [], headers: [], body: "", timeout: 0, verify_tls: true },
    auth: { type: "none", username: "", key_name: "X-API-Key", key_location: "header" },
    response: { records_path: "", record_key: "", version_field: "" },
    pagination: {
      type: "none",
      page_param: "page",
      offset_param: "offset",
      size_param: "page_size",
      page_size: 100,
      start_page: 1,
      cursor_path: "",
      cursor_param: "cursor",
      next_link_path: "",
      max_pages: 1000,
    },
    incremental: { mode: "none", param: "", field: "", format: "iso", overlap_seconds: 0, initial_value: "" },
    target: {
      table: "data",
      resource: "records",
      fields: { name: "", code: "", parent: "", item: "", location: "", period: "", value: "", occurred_at: "" },
    },
    mapping_enabled: false,
    mapping: { table: "", columns: [] },
    lookup_enabled: false,
    lookup: {
      url: "",
      params: [],
      search_param: "q",
      id_param: "",
      limit_param: "limit",
      records_path: "",
      value_field: "id",
      label_field: "name",
    },
    retry: { attempts: 3, wait_min: 1, wait_max: 30, max_run_attempts: 3 },
  };
}

/** A saved HTTP connection as editor values (the secret stays on the server). */
export function fromConnection(connection: HttpConnection): ConnectionFormValues {
  const spec = connection.spec;
  const defaults = defaultValues();
  return {
    name: connection.name,
    description: connection.description ?? "",
    interval_minutes: connection.interval_minutes,
    usage: connection.usage ?? "pull",
    search_index: connection.search_index ?? false,
    active: connection.status === "active",
    secret: "",
    request: {
      method: spec.request.method,
      url: spec.request.url,
      params: toPairs(spec.request.params),
      headers: toPairs(spec.request.headers),
      body: spec.request.body == null ? "" : JSON.stringify(spec.request.body, null, 2),
      timeout: spec.request.timeout ?? 0,
      verify_tls: spec.request.verify_tls,
    },
    auth: {
      type: spec.auth.type,
      username: spec.auth.username ?? "",
      key_name: spec.auth.key_name,
      key_location: spec.auth.key_location,
    },
    response: {
      records_path: spec.response.records_path,
      record_key: spec.response.record_key ?? "",
      version_field: spec.response.version_field ?? "",
    },
    pagination: {
      ...spec.pagination,
      size_param: spec.pagination.size_param ?? "",
      cursor_path: spec.pagination.cursor_path ?? "",
      next_link_path: spec.pagination.next_link_path ?? "",
    },
    incremental: {
      ...spec.incremental,
      param: spec.incremental.param ?? "",
      field: spec.incremental.field ?? "",
      initial_value: spec.incremental.initial_value ?? "",
    },
    target: spec.target
      ? {
          table: spec.target.table,
          resource: spec.target.resource,
          fields: Object.fromEntries(
            Object.keys(defaults.target.fields).map((key) => [
              key,
              spec.target.fields[key as keyof typeof spec.target.fields] ?? "",
            ]),
          ) as typeof defaults.target.fields,
        }
      : defaults.target,
    mapping_enabled: Boolean(spec.mapping),
    mapping: spec.mapping
      ? {
          table: spec.mapping.table,
          columns: spec.mapping.columns.map((column) => ({ ...column, path: column.path ?? "" })),
        }
      : defaults.mapping,
    lookup_enabled: Boolean(spec.lookup),
    lookup: spec.lookup
      ? {
          url: spec.lookup.url ?? "",
          params: toPairs(spec.lookup.params),
          search_param: spec.lookup.search_param ?? "",
          id_param: spec.lookup.id_param ?? "",
          limit_param: spec.lookup.limit_param ?? "",
          records_path: spec.lookup.records_path ?? "",
          value_field: spec.lookup.value_field,
          label_field: spec.lookup.label_field,
        }
      : defaults.lookup,
    retry: spec.retry,
  };
}

/** Validated editor values as the API's `ConnectionSpec`. */
export function toSpec(values: ConnectionFormOutput): ConnectionSpec {
  const { request, auth, response, pagination, incremental, target, mapping, lookup, retry } = values;
  return {
    request: {
      method: request.method,
      url: request.url,
      params: fromPairs(request.params),
      headers: fromPairs(request.headers),
      body: request.method === "POST" && request.body ? JSON.parse(request.body) : null,
      timeout: request.timeout > 0 ? request.timeout : null,
      verify_tls: request.verify_tls,
    },
    auth: { ...auth, username: auth.type === "basic" ? auth.username : null },
    response: {
      records_path: response.records_path,
      record_key: orNull(response.record_key),
      version_field: orNull(response.version_field),
    },
    pagination: {
      ...pagination,
      size_param: orNull(pagination.size_param),
      cursor_path: orNull(pagination.cursor_path),
      next_link_path: orNull(pagination.next_link_path),
    },
    incremental: {
      ...incremental,
      param: orNull(incremental.param),
      field: orNull(incremental.field),
      initial_value: orNull(incremental.initial_value),
    },
    target: {
      table: target.table,
      resource: target.resource,
      fields: Object.fromEntries(Object.entries(target.fields).map(([key, path]) => [key, orNull(path)])),
    },
    mapping: values.mapping_enabled
      ? {
          table: mapping.table,
          columns: mapping.columns.map((column) => ({ name: column.name, type: column.type, path: orNull(column.path) })),
          order_by: [],
        }
      : null,
    lookup: values.lookup_enabled
      ? {
          url: orNull(lookup.url),
          params: fromPairs(lookup.params),
          search_param: orNull(lookup.search_param),
          id_param: orNull(lookup.id_param),
          limit_param: orNull(lookup.limit_param),
          records_path: orNull(lookup.records_path),
          value_field: lookup.value_field,
          label_field: lookup.label_field,
        }
      : null,
    retry,
  };
}

export function toCreate(values: ConnectionFormOutput): ConnectionCreate & { spec: ConnectionSpec } {
  return {
    type: "http",
    name: values.name,
    description: orNull(values.description),
    spec: toSpec(values),
    secret: values.auth.type === "none" ? null : orNull(values.secret),
    interval_minutes: values.interval_minutes,
    usage: values.usage,
    search_index: values.search_index,
    active: values.active,
  };
}

/** An update: an empty secret field keeps the stored secret. */
export function toUpdate(values: ConnectionFormOutput): ConnectionUpdate & { spec: ConnectionSpec } {
  const { active: _active, type: _type, ...create } = toCreate(values);
  if (!create.secret) delete create.secret;
  return create;
}
