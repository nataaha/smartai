/**
 * The form runtime contract served by `GET /forms/{id}/runtime` (formEngine 1.0).
 * Mirrors `smartai/server/forms/schemas.py`; `GET /forms/spec` is the source of truth.
 */

/** A JSON expression — see expressions.ts. Never code. */
export type Expression = unknown;

export type JsonSchema = {
  type?: string | string[];
  title?: string;
  description?: string;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  items?: JsonSchema;
  enum?: unknown[];
  format?: string;
  pattern?: string;
  minLength?: number;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  minItems?: number;
  maxItems?: number;
  default?: unknown;
  [keyword: string]: unknown;
};

export type Option = { value: unknown; label?: string | null };

/** How a connection-backed field looks values up: the source itself, ClickHouse, or Typesense. */
export type LookupMode = "live" | "cache" | "index";

/**
 * Where a field's options come from. `connection`: `GET /connections/{connection}/lookup`
 * as the user types; the server checks a saved value is one the connection knows.
 */
export type DataSource = {
  type: "static" | "api" | "ref" | "connection";
  options?: Option[] | null;
  url?: string | null;
  ref?: string | null;
  valueKey?: string;
  labelKey?: string;
  /** connection: its id, what to look up in it (empty: its first resource) and how. */
  connection?: string | null;
  resource?: string | null;
  mode?: LookupMode;
  /** connection: characters typed before searching (default 2) and options shown (default 20). */
  minChars?: number;
  limit?: number;
  /** connection: a field whose value is the parent id the options are filtered on. */
  parentField?: string | null;
  /** connection: check on save that the value is known (default true), and the error when not. */
  verify?: boolean;
  message?: string | null;
};

/** One option a connection lookup returned. */
export type LookupOption = { value: string; label: string; code?: string | null; parent?: string | null };

export type LookupResult = {
  connection_id: string;
  resource: string;
  mode: LookupMode;
  options: LookupOption[];
  cached: boolean;
};

/** A connection form fields can use (`GET /connections/lookups`). */
export type FormConnection = {
  id: string;
  name: string;
  type: "http" | "dhis2";
  organization?: string | null;
  capabilities: string[];
  resources: string[];
  modes: LookupMode[];
};

export type Breakpoint = "xs" | "sm" | "md" | "lg";
export type ColSpan = number | Partial<Record<Breakpoint, number | null>> | null;

export type TableColumn = {
  name: string;
  component?: string;
  label?: string | null;
  placeholder?: string | null;
  props?: Record<string, unknown>;
  options?: Option[] | null;
  dataSource?: DataSource | null;
  readOnly?: boolean;
};

export type UIField = TableColumn & {
  description?: string | null;
  /** A remote validator: the value must be one this connection source knows. */
  lookup?: DataSource | null;
  colSpan?: ColSpan;
  visibleWhen?: Expression;
  behavior?: { mode: RuleMode; expression: Expression } | null;
  array?: { itemSchema?: JsonSchema | null } | null;
  columns?: TableColumn[] | null;
};

export type UISection = {
  id: string;
  title?: string | null;
  description?: string | null;
  fields: string[];
  /** "review": a read-only summary of the whole form; "subform": the records of `subform`. */
  component?: string | null;
  /** With `component: "subform"`: the id of the `subforms` link shown in this section. */
  subform?: string | null;
};

/**
 * Records of another form that belong to an instance of this one (the lab requests
 * of a patient profile). Each is an instance of `form` whose `parentId` is this one.
 */
export type SubformLink = {
  id: string;
  /** Key of the child form. */
  form: string;
  label?: string | null;
  description?: string | null;
  /** Child fields shown in the list of records. */
  columns?: string[];
  minItems?: number | null;
  maxItems?: number | null;
};

export type UISchema = {
  layout: { type: "grid" | "stepper" | "tabs"; columns: number; gap: number };
  fields: UIField[];
  steps: UISection[];
  submitLabel?: string | null;
};

export type RuleMode = "calculated" | "default" | "suggested";

export type Rule = {
  id: string;
  type: "visibility" | "validation" | "calculation";
  target: string;
  when?: Expression;
  expression?: Expression;
  rule?: Expression;
  mode?: RuleMode;
  message?: string | null;
  priority?: number;
  enabled?: boolean;
};

export type FileRef = { id: string; filename: string; contentType: string; size: number };

export type UserContext = {
  id: string;
  name?: string | null;
  /** The Casdoor organisation the user belongs to. */
  organization?: string | null;
  roles: string[];
  groups: string[];
  permissions?: string[];
  isAdmin: boolean;
  /** May author forms for their organisation (Casdoor role or `forms:design` permission). */
  isDesigner?: boolean;
};

/** `GET /forms/me`: the caller and what the navigation should offer them. */
export type Me = {
  user: UserContext;
  capabilities: { design: boolean; manageAllOrganizations: boolean };
};

export type AvailableTransition = { action: string; label: string; to: string; requireComment: boolean };

export type FormInstance = {
  id: string;
  formId: string;
  formVersion: number;
  state: string;
  data: FormValues;
  assignedTo?: string | null;
  createdBy: string;
  organization?: string | null;
  /** Sub-form records: the instance they belong to, and its form. */
  parentId?: string | null;
  parentFormId?: string | null;
  createdAt: string;
  updatedAt: string;
};

export type FormValues = Record<string, unknown>;
export type FormMode = "edit" | "view";

export type RuntimeForm = {
  form: {
    id: string;
    version: number;
    status: "draft" | "published" | "archived";
    formEngine: string;
    name: string;
    description?: string | null;
  };
  schema: JsonSchema;
  ui: UISchema;
  rules: Rule[];
  lookups: Record<string, DataSource>;
  workflow: { state: string; states: string[]; availableTransitions: AvailableTransition[] };
  permissions: { canView: boolean; canEdit: boolean; canSubmit: boolean; actions: Record<string, boolean> };
  context: { user: UserContext; mode: FormMode };
  instance?: FormInstance | null;
  data: FormValues;
  subforms?: SubformLink[];
  /** The record this one belongs to (a sub-form record, existing or new). */
  parent?: FormInstance | null;
  parentFormName?: string | null;
};

export type FormSummary = {
  id: string;
  name: string;
  description?: string | null;
  category?: string | null;
  tags: string[];
  version: number;
  status: "draft" | "published" | "archived";
  publishedVersion?: number | null;
  updatedAt: string;
  /** Owning organisation; null for a form shared with every organisation. */
  organization?: string | null;
  /** The caller may fill it in / sees everyone's submissions / may change the definition. */
  canCreate?: boolean;
  canReview?: boolean;
  canDesign?: boolean;
  /** `false`: only filled in as a sub-form record of another form. */
  standalone?: boolean;
};

/** An instance with the workflow steps open to the caller (`GET /forms/inbox`, `/forms/mine`). */
export type InboxItem = {
  instance: FormInstance;
  formName: string;
  category?: string | null;
  availableTransitions: AvailableTransition[];
};
export type Inbox = { items: InboxItem[]; total: number };

/** Who may do something (`Authorization` in the Form Definition Language). */
export type Authorization = {
  any?: Authorization[] | null;
  all?: Authorization[] | null;
  role?: string | null;
  group?: string | null;
  user?: string | null;
  roles?: string[] | null;
  groups?: string[] | null;
  users?: string[] | null;
  owner?: boolean | null;
  expression?: Expression;
};

export type Transition = {
  from: string | string[];
  to: string;
  action: string;
  label?: string | null;
  authorization?: Authorization | null;
  when?: Expression;
  requireComment?: boolean;
  assignTo?: string | null;
};

/** A complete form definition (`GET|PUT /forms/{id}`), as designers edit it. */
export type FormDefinition = {
  id: string;
  version?: number;
  status?: "draft" | "published" | "archived";
  formEngine: string;
  metadata: { name: string; description?: string | null; category?: string | null; tags: string[] };
  data: { schema: JsonSchema };
  ui: UISchema;
  rules: Rule[];
  workflow: {
    enabled?: boolean;
    states: string[];
    initial: string;
    editableStates?: string[] | null;
    transitions: Transition[];
  };
  permissions: {
    view?: Authorization | null;
    create?: Authorization | null;
    edit?: Authorization | null;
    transitions?: Record<string, Authorization>;
  };
  dataSources?: Record<string, DataSource>;
  subforms?: SubformLink[];
  /** `false`: only filled in as a sub-form record of another form. Default true. */
  standalone?: boolean;
  [key: string]: unknown;
};

export type FormEvent = {
  id: string;
  eventType: string;
  action?: string | null;
  fromState?: string | null;
  toState?: string | null;
  actor: string;
  comment?: string | null;
  occurredAt: string;
};

export type WorkflowStatus = RuntimeForm["workflow"] & { events: FormEvent[] };
/** `GET /forms/samples`: a ready-made set of linked forms. */
export type SampleBundle = { id: string; name: string; description?: string | null; main: string; forms: string[] };
export type SampleInstallResult = { sample: string; installed: string[]; skipped: string[]; main: string };

export type InstanceList = { items: FormInstance[]; total: number; limit: number; offset: number };

/** Field path -> messages, as the server reports validation errors. */
export type FieldErrors = Record<string, string[]>;
