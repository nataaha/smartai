/** Shapes of the FastAPI `/connections` API (snake_case, as the server sends them). */

/**
 * `http`: an HTTP connection (any JSON API); `dhis2`: a DHIS2 connection; `fhir`: a FHIR R4 server;
 * `hl7v2`: a sender pushing HL7 v2 messages to the MLLP listener.
 */
export type ConnectionType = "http" | "dhis2" | "fhir" | "hl7v2";
export type Dhis2Stream = "data" | "tracker" | "metadata";

export type AuthType = "none" | "bearer" | "basic" | "api_key";
export type PaginationType = "none" | "page" | "offset" | "cursor" | "next_link";
export type IncrementalMode = "none" | "fetch_time" | "record_field";

export type ColumnMapping = { name: string; type: string; path?: string | null };

/** What a connection is for: scheduled pulls into ClickHouse, form lookups, or both. */
export type ConnectionUsage = "pull" | "forms" | "both";
/** How a form field looks values up: the source itself, ClickHouse, or Typesense. */
export type LookupMode = "live" | "cache" | "index";

/** Paths in the record promoted to typed columns of the shared tables. */
export type PromotedFields = {
  name?: string | null;
  code?: string | null;
  parent?: string | null;
  item?: string | null;
  location?: string | null;
  period?: string | null;
  value?: string | null;
  occurred_at?: string | null;
};

/** The shared table records land in: `connection_data` or `connection_metadata` (lookup lists). */
export type TargetSpec = { table: "data" | "metadata"; resource: string; fields: PromotedFields };

/** A live search request form fields send to the API. */
export type LookupSpec = {
  url?: string | null;
  params: Record<string, string>;
  search_param?: string | null;
  id_param?: string | null;
  limit_param?: string | null;
  records_path?: string | null;
  value_field: string;
  label_field: string;
};

export type ConnectionSpec = {
  request: {
    method: "GET" | "POST";
    url: string;
    params: Record<string, string>;
    headers: Record<string, string>;
    body?: unknown;
    timeout?: number | null;
    verify_tls: boolean;
  };
  auth: { type: AuthType; username?: string | null; key_name: string; key_location: "header" | "query" };
  response: { records_path: string; record_key?: string | null; version_field?: string | null };
  pagination: {
    type: PaginationType;
    page_param: string;
    offset_param: string;
    size_param?: string | null;
    page_size: number;
    start_page: number;
    cursor_path?: string | null;
    cursor_param: string;
    next_link_path?: string | null;
    max_pages: number;
  };
  incremental: {
    mode: IncrementalMode;
    param?: string | null;
    field?: string | null;
    format: string;
    overlap_seconds: number;
    initial_value?: string | null;
  };
  target: TargetSpec;
  /** A typed view over the connection's rows. */
  mapping?: { table: string; columns: ColumnMapping[]; order_by: string[] } | null;
  lookup?: LookupSpec | null;
  retry: { attempts: number; wait_min: number; wait_max: number; max_run_attempts: number };
};

/** A DHIS2 connection's spec: server, scope, one schedule per stream, tuning. The password is the secret. */
export type Dhis2Spec = {
  url: string;
  username: string;
  source_id: string;
  data_sets: string[];
  programs: string[];
  org_units: string[];
  metadata_resources: string[];
  /** Minutes between runs per stream; 0 = off. */
  streams: Record<Dhis2Stream, number>;
  initial_lookback_days: number;
  overlap_seconds: number;
  page_size: number;
  timeout: number;
  max_connections: number;
  tracker_legacy_params: boolean;
  retry: { max_run_attempts: number };
};

export type FhirAuthType = "none" | "basic" | "bearer" | "client_credentials";

/** One resource type a FHIR connection reads, and the shared table it lands in (default by type). */
export type FhirResource = { type: string; params: Record<string, string>; table?: "data" | "metadata" | null };

/** A FHIR connection's spec. The password, token or client secret is the secret. */
export type FhirSpec = {
  url: string;
  auth: {
    type: FhirAuthType;
    username?: string | null;
    token_url?: string | null;
    client_id?: string | null;
    scope?: string | null;
  };
  resources: FhirResource[];
  /** Canonical ValueSet URLs coded form fields can pick from. */
  value_sets: string[];
  page_size: number;
  max_pages: number;
  overlap_seconds: number;
  initial_since?: string | null;
  timeout: number;
  verify_tls: boolean;
  headers: Record<string, string>;
  retry: { attempts: number; max_run_attempts: number };
};

/** An HL7 v2 sender, as the MLLP listener recognises it (MSH-3 / MSH-4, its addresses). */
export type Hl7Spec = {
  sending_application?: string | null;
  sending_facility?: string | null;
  allowed_peers: string[];
  message_types: string[];
  store_raw: boolean;
};

type ConnectionBase = {
  id: string;
  name: string;
  description?: string | null;
  organization?: string | null;
  usage: ConnectionUsage;
  /** The URL it reads from (no query string). */
  source?: string | null;
  /** The tag in its ClickHouse rows. */
  source_id: string;
  search_index: boolean;
  /** pull, forms, data, metadata, live_query, search_index. */
  capabilities: string[];
  /** What form fields can look up in it. */
  resources: string[];
  has_secret: boolean;
  /** HTTP: minutes between runs. DHIS2: the shortest enabled stream interval. */
  interval_minutes: number;
  status: "active" | "stopped";
  watermark?: string | null;
  /** DHIS2: the watermark of each stream. */
  watermarks?: Partial<Record<Dhis2Stream, string>>;
  last_run_at?: string | null;
  last_status?: string | null;
  last_error?: string | null;
  last_records?: number | null;
  created_by?: string | null;
  updated_by?: string | null;
  created_at: string;
  updated_at: string;
  schedule_warning?: string | null;
  warehouse_warning?: string | null;
};

export type HttpConnection = ConnectionBase & { type: "http"; spec: ConnectionSpec };
export type Dhis2Connection = ConnectionBase & { type: "dhis2"; spec: Dhis2Spec };
export type FhirConnection = ConnectionBase & { type: "fhir"; spec: FhirSpec };
export type Hl7Connection = ConnectionBase & { type: "hl7v2"; spec: Hl7Spec };
export type Connection = HttpConnection | Dhis2Connection | FhirConnection | Hl7Connection;

export type ConnectionCreate = {
  type?: ConnectionType;
  name: string;
  description?: string | null;
  spec: ConnectionSpec | Dhis2Spec | FhirSpec | Hl7Spec;
  secret?: string | null;
  /** HTTP only. */
  interval_minutes?: number;
  usage?: ConnectionUsage;
  search_index?: boolean;
  active?: boolean;
};

export type ConnectionUpdate = Partial<Omit<ConnectionCreate, "active" | "type">> & {
  clear_secret?: boolean;
  reset_watermark?: boolean;
};

export type ConnectionRun = {
  id: string;
  workflow_id: string;
  trigger: "schedule" | "manual" | "backfill";
  /** DHIS2: the stream the run synced. */
  stream?: Dhis2Stream | null;
  status: "running" | "succeeded" | "failed" | "cancelled";
  started_at: string;
  finished_at?: string | null;
  records: number;
  pages: number;
  watermark?: string | null;
  error?: string | null;
};

export type ConnectionTest = {
  /** For an unsaved connection (default http); a saved one keeps its own. */
  type?: ConnectionType;
  spec?: ConnectionSpec | Dhis2Spec | FhirSpec | Hl7Spec;
  /** HL7 v2: a message to check against the connection and parse. */
  sample_message?: string;
  secret?: string | null;
  watermark?: string | null;
};

/** DHIS2: reload an inclusive period range of one stream (metadata needs none). */
export type BackfillRange = { stream: Dhis2Stream; start?: string | null; end?: string | null };

export type ConnectionTestResult = {
  ok: boolean;
  status_code?: number | null;
  url?: string | null;
  watermark_sent?: string | null;
  records: number;
  sample: Record<string, unknown>[];
  mapped: { row?: Record<string, string | null> | null; error?: string | null }[];
  error?: string | null;
};

export type ConnectionCapabilities = {
  view: boolean;
  create: boolean;
  update: boolean;
  delete: boolean;
  run: boolean;
  manage_all_organizations: boolean;
};

/** What a device or system needs to send HL7 v2 messages to the MLLP listener. */
export type Hl7Endpoint = {
  address?: string | null;
  domain?: string | null;
  ip_addresses: string[];
  port: number;
  tls: boolean;
  transport: string;
  framing: string;
  acknowledgement: string;
  charset: string;
  max_message_bytes: number;
  idle_timeout_seconds: number;
};

export type ConnectionsMe = {
  organization?: string | null;
  capabilities: ConnectionCapabilities;
  /** Where HL7 v2 senders connect, when configured (`hl7.public_address`). */
  hl7_listener?: string | null;
  /** The listener's connection details, for setting up a sender. */
  hl7_endpoint?: Hl7Endpoint | null;
};
