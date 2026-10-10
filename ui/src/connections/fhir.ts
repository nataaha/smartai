/**
 * The FHIR connection editor's form model: zod validation for UX (the server
 * validates again), the defaults of a new FHIR connection, and conversion between
 * the editor's values and the API's `FhirSpec`.
 *
 * Resources are edited as lines of FHIR search, `Observation?category=vital-signs`;
 * a `metadata:` or `data:` prefix overrides the shared table (by default
 * administrative resources — Organization, Location, Practitioner, … — are metadata).
 */
import { z } from "zod";
import type { ConnectionCreate, ConnectionUpdate, FhirConnection, FhirResource, FhirSpec } from "./types";

export const FHIR_METADATA_TYPES = [
  "Organization",
  "Location",
  "Practitioner",
  "PractitionerRole",
  "HealthcareService",
  "Endpoint",
  "Device",
  "Medication",
  "Substance",
  "ActivityDefinition",
  "PlanDefinition",
  "Questionnaire",
  "Group",
];

export const FHIR_DEFAULT_RESOURCES = [
  "Organization",
  "Location",
  "Practitioner",
  "Patient",
  "Encounter",
  "Observation",
  "Condition",
];

const RESERVED_PARAMS = ["_count", "_lastUpdated", "_getpages", "_getpagesoffset"];
const RESOURCE_LINE = /^(?:(data|metadata):)?([A-Z][A-Za-z]{1,63})(?:\?(.*))?$/;
const optionalText = z.string().trim().optional().default("");
const lines = (text: string) =>
  text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

/** `metadata:Patient?active=true` -> `{ type, params, table }`, or an error message. */
export function parseResourceLine(line: string): FhirResource | string {
  const match = RESOURCE_LINE.exec(line);
  if (!match) return `“${line}” is not ResourceType?param=value`;
  const params = Object.fromEntries(new URLSearchParams(match[3] ?? ""));
  const reserved = RESERVED_PARAMS.filter((name) => name in params);
  if (reserved.length) return `${reserved.join(", ")} is set by the connection`;
  return { type: match[2], params, table: (match[1] as FhirResource["table"]) ?? null };
}

export function resourceLine(resource: FhirResource): string {
  const query = new URLSearchParams(resource.params).toString();
  const prefix = resource.table ? `${resource.table}:` : "";
  return `${prefix}${resource.type}${query ? `?${query}` : ""}`;
}

export const tableOf = (resource: FhirResource) =>
  resource.table ?? (FHIR_METADATA_TYPES.includes(resource.type) ? "metadata" : "data");

export const fhirFormSchema = z
  .object({
    name: z.string().trim().min(1, "Give the connection a name"),
    description: optionalText,
    usage: z.enum(["pull", "forms", "both"]),
    search_index: z.boolean(),
    active: z.boolean(),
    interval_minutes: z.coerce.number().int().min(1, "At least 1 minute"),
    url: z
      .string()
      .trim()
      .regex(/^https?:\/\/[^\s/]+/i, "An http:// or https:// URL"),
    auth_type: z.enum(["none", "basic", "bearer", "client_credentials"]),
    username: optionalText,
    token_url: optionalText,
    client_id: optionalText,
    scope: optionalText,
    secret: optionalText,
    resources: z.string(),
    value_sets: optionalText,
    page_size: z.coerce.number().int().min(1).max(5000),
    max_pages: z.coerce.number().int().min(1),
    overlap_seconds: z.coerce.number().int().min(0),
    initial_since: optionalText,
    timeout: z.coerce.number().positive().max(600),
    verify_tls: z.boolean(),
    attempts: z.coerce.number().int().min(1).max(10),
    max_run_attempts: z.coerce.number().int().min(1).max(20),
  })
  .superRefine((values, ctx) => {
    const parsed = lines(values.resources).map(parseResourceLine);
    if (parsed.length === 0) ctx.addIssue({ code: "custom", path: ["resources"], message: "Read at least one resource type" });
    const error = parsed.find((item): item is string => typeof item === "string");
    if (error) ctx.addIssue({ code: "custom", path: ["resources"], message: error });
    const types = parsed.filter((item): item is FhirResource => typeof item !== "string").map((item) => item.type);
    const twice = types.find((type, index) => types.indexOf(type) !== index);
    if (twice) ctx.addIssue({ code: "custom", path: ["resources"], message: `${twice} is listed twice` });
    if (values.auth_type === "basic" && !values.username) {
      ctx.addIssue({ code: "custom", path: ["username"], message: "Basic authentication needs a username" });
    }
    if (values.auth_type === "client_credentials") {
      if (!values.client_id) ctx.addIssue({ code: "custom", path: ["client_id"], message: "The client id" });
      if (!/^https?:\/\//i.test(values.token_url)) {
        ctx.addIssue({ code: "custom", path: ["token_url"], message: "The token endpoint URL" });
      }
    }
    const readsMetadata = parsed.some((item) => typeof item !== "string" && tableOf(item) === "metadata");
    if (values.search_index && (values.usage === "forms" || !readsMetadata)) {
      ctx.addIssue({ code: "custom", path: ["search_index"], message: "Only pulled metadata resources can be indexed" });
    }
  });

export type FhirFormValues = z.input<typeof fhirFormSchema>;
export type FhirFormOutput = z.output<typeof fhirFormSchema>;

export function fhirDefaultValues(): FhirFormValues {
  return {
    name: "FHIR connection",
    description: "",
    usage: "pull",
    search_index: false,
    active: true,
    interval_minutes: 60,
    url: "",
    auth_type: "none",
    username: "",
    token_url: "",
    client_id: "",
    scope: "system/*.read",
    secret: "",
    resources: FHIR_DEFAULT_RESOURCES.join("\n"),
    value_sets: "",
    page_size: 200,
    max_pages: 1000,
    overlap_seconds: 300,
    initial_since: "",
    timeout: 60,
    verify_tls: true,
    attempts: 3,
    max_run_attempts: 3,
  };
}

/** A saved FHIR connection as editor values (the secret stays on the server). */
export function fromFhirConnection(connection: FhirConnection): FhirFormValues {
  const { spec } = connection;
  return {
    name: connection.name,
    description: connection.description ?? "",
    usage: connection.usage ?? "pull",
    search_index: connection.search_index ?? false,
    active: connection.status === "active",
    interval_minutes: connection.interval_minutes,
    url: spec.url,
    auth_type: spec.auth.type,
    username: spec.auth.username ?? "",
    token_url: spec.auth.token_url ?? "",
    client_id: spec.auth.client_id ?? "",
    scope: spec.auth.scope ?? "",
    secret: "",
    resources: spec.resources.map(resourceLine).join("\n"),
    value_sets: spec.value_sets.join("\n"),
    page_size: spec.page_size,
    max_pages: spec.max_pages,
    overlap_seconds: spec.overlap_seconds,
    initial_since: spec.initial_since ?? "",
    timeout: spec.timeout,
    verify_tls: spec.verify_tls,
    attempts: spec.retry.attempts,
    max_run_attempts: spec.retry.max_run_attempts,
  };
}

const orNull = (text: string) => (text ? text : null);

/** Validated editor values as the API's `FhirSpec` (headers are kept from the saved spec). */
export function toFhirSpec(values: FhirFormOutput, saved?: FhirSpec): FhirSpec {
  const basic = values.auth_type === "basic";
  const client = values.auth_type === "client_credentials";
  return {
    url: values.url.replace(/\/+$/, ""),
    auth: {
      type: values.auth_type,
      username: basic ? values.username : null,
      token_url: client ? values.token_url : null,
      client_id: client ? values.client_id : null,
      scope: client ? orNull(values.scope) : null,
    },
    resources: lines(values.resources).map((line) => parseResourceLine(line) as FhirResource),
    value_sets: lines(values.value_sets),
    page_size: values.page_size,
    max_pages: values.max_pages,
    overlap_seconds: values.overlap_seconds,
    initial_since: orNull(values.initial_since),
    timeout: values.timeout,
    verify_tls: values.verify_tls,
    headers: saved?.headers ?? {},
    retry: { attempts: values.attempts, max_run_attempts: values.max_run_attempts },
  };
}

export function toFhirCreate(values: FhirFormOutput): ConnectionCreate {
  return {
    type: "fhir",
    name: values.name,
    description: values.description || null,
    spec: toFhirSpec(values),
    secret: values.auth_type === "none" ? null : orNull(values.secret),
    interval_minutes: values.interval_minutes,
    usage: values.usage,
    search_index: values.search_index,
    active: values.active,
  };
}

/** An update: an empty secret field keeps the stored secret. */
export function toFhirUpdate(values: FhirFormOutput, saved?: FhirSpec): ConnectionUpdate {
  const { active: _active, type: _type, ...create } = toFhirCreate(values);
  create.spec = toFhirSpec(values, saved);
  if (!create.secret) delete create.secret;
  return create;
}
