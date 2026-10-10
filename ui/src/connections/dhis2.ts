/**
 * The DHIS2 connection editor's form model: zod validation for UX (the server
 * validates again), the preconfigured defaults of a new DHIS2 connection, and
 * conversion between the editor's values and the API's `Dhis2Spec`.
 *
 * Id lists (data sets, programs, org units, metadata resources) are edited as
 * text — comma- or newline-separated.
 */
import { z } from "zod";
import type { ConnectionCreate, ConnectionType, ConnectionUpdate, Dhis2Connection, Dhis2Spec, Dhis2Stream } from "./types";

export const CONNECTION_TYPE_LABELS: Record<ConnectionType, string> = {
  http: "HTTP connection",
  dhis2: "DHIS2 connection",
  fhir: "FHIR connection",
  hl7v2: "HL7 v2 connection",
};

export const DHIS2_STREAMS: { stream: Dhis2Stream; label: string; hint: string }[] = [
  { stream: "data", label: "Aggregate data", hint: "Data values of the data sets" },
  { stream: "tracker", label: "Tracker", hint: "Events and enrollments of the programs" },
  { stream: "metadata", label: "Metadata", hint: "Names to join onto the facts" },
];

export const DEFAULT_METADATA_RESOURCES = [
  "dataElements",
  "categoryOptionCombos",
  "organisationUnits",
  "dataSets",
  "programs",
  "programStages",
  "trackedEntityAttributes",
];

const SOURCE_ID = /^[A-Za-z0-9_-]{1,63}$/;
const optionalText = z.string().trim().optional().default("");
const interval = z.coerce.number().int().min(0, "0 (off) or more");

export const dhis2FormSchema = z.object({
  name: z.string().trim().min(1, "Give the connection a name"),
  description: optionalText,
  usage: z.enum(["pull", "forms", "both"]),
  search_index: z.boolean(),
  active: z.boolean(),
  url: z
    .string()
    .trim()
    .regex(/^https?:\/\/[^\s/]+/i, "An http:// or https:// URL"),
  username: z.string().trim().min(1, "The DHIS2 user to sign in as"),
  password: optionalText,
  source_id: z.string().trim().regex(SOURCE_ID, "Letters, digits, _ and - only"),
  data_sets: optionalText,
  programs: optionalText,
  org_units: optionalText,
  metadata_resources: optionalText,
  streams: z.object({ data: interval, tracker: interval, metadata: interval }),
  initial_lookback_days: z.coerce.number().int().min(0),
  overlap_seconds: z.coerce.number().int().min(0),
  page_size: z.coerce.number().int().min(1).max(100_000),
  timeout: z.coerce.number().positive().max(3600),
  max_connections: z.coerce.number().int().min(1).max(50),
  tracker_legacy_params: z.boolean(),
  max_run_attempts: z.coerce.number().int().min(1).max(20),
}).superRefine((values, ctx) => {
  if (values.search_index && values.usage === "forms") {
    ctx.addIssue({ code: "custom", path: ["search_index"], message: "Only pulled metadata can be indexed" });
  }
});

export type Dhis2FormValues = z.input<typeof dhis2FormSchema>;
export type Dhis2FormOutput = z.output<typeof dhis2FormSchema>;

const splitIds = (text: string) =>
  text
    .split(/[\s,]+/)
    .map((item) => item.trim())
    .filter(Boolean);
const joinIds = (ids: string[]) => ids.join("\n");

/** A new DHIS2 connection, preconfigured: every stream on, the usual metadata, 30 days of history. */
export function dhis2DefaultValues(): Dhis2FormValues {
  return {
    name: "DHIS2 connection",
    description: "",
    usage: "pull",
    search_index: false,
    active: true,
    url: "",
    username: "",
    password: "",
    source_id: "",
    data_sets: "",
    programs: "",
    org_units: "",
    metadata_resources: joinIds(DEFAULT_METADATA_RESOURCES),
    streams: { data: 15, tracker: 15, metadata: 360 },
    initial_lookback_days: 30,
    overlap_seconds: 300,
    page_size: 1000,
    timeout: 120,
    max_connections: 5,
    tracker_legacy_params: false,
    max_run_attempts: 5,
  };
}

/** A source id suggested from the server's host name (`play.dhis2.org` → `play`). */
export function suggestSourceId(url: string): string {
  try {
    const host = new URL(url).hostname;
    return host.split(".")[0].replace(/[^A-Za-z0-9_-]/g, "-").slice(0, 63);
  } catch {
    return "";
  }
}

/** A saved DHIS2 connection as editor values (the password stays on the server). */
export function fromDhis2Connection(connection: Dhis2Connection): Dhis2FormValues {
  const { spec } = connection;
  return {
    name: connection.name,
    description: connection.description ?? "",
    usage: connection.usage ?? "pull",
    search_index: connection.search_index ?? false,
    active: connection.status === "active",
    url: spec.url,
    username: spec.username,
    password: "",
    source_id: spec.source_id,
    data_sets: joinIds(spec.data_sets),
    programs: joinIds(spec.programs),
    org_units: joinIds(spec.org_units),
    metadata_resources: joinIds(spec.metadata_resources),
    streams: { ...spec.streams },
    initial_lookback_days: spec.initial_lookback_days,
    overlap_seconds: spec.overlap_seconds,
    page_size: spec.page_size,
    timeout: spec.timeout,
    max_connections: spec.max_connections,
    tracker_legacy_params: spec.tracker_legacy_params,
    max_run_attempts: spec.retry.max_run_attempts,
  };
}

/** Validated editor values as the API's `Dhis2Spec`. */
export function toDhis2Spec(values: Dhis2FormOutput): Dhis2Spec {
  return {
    url: values.url,
    username: values.username,
    source_id: values.source_id,
    data_sets: splitIds(values.data_sets),
    programs: splitIds(values.programs),
    org_units: splitIds(values.org_units),
    metadata_resources: splitIds(values.metadata_resources),
    streams: values.streams,
    initial_lookback_days: values.initial_lookback_days,
    overlap_seconds: values.overlap_seconds,
    page_size: values.page_size,
    timeout: values.timeout,
    max_connections: values.max_connections,
    tracker_legacy_params: values.tracker_legacy_params,
    retry: { max_run_attempts: values.max_run_attempts },
  };
}

export function toDhis2Create(values: Dhis2FormOutput): ConnectionCreate {
  return {
    type: "dhis2",
    name: values.name,
    description: values.description || null,
    spec: toDhis2Spec(values),
    secret: values.password || null,
    usage: values.usage,
    search_index: values.search_index,
    active: values.active,
  };
}

/** An update: an empty password field keeps the stored password. */
export function toDhis2Update(values: Dhis2FormOutput): ConnectionUpdate {
  const { active: _active, type: _type, ...create } = toDhis2Create(values);
  if (!create.secret) delete create.secret;
  return create;
}
