/**
 * The form builder edits a `FormDefinition` directly — the same document the
 * server stores — so nothing the builder does not understand is ever lost:
 * every function here copies the definition and changes only what it names.
 *
 * A field lives in three places: `data.schema.properties` (what is valid),
 * `data.schema.required`, and `ui.fields` (how it is shown); `ui.steps` lists
 * field names per section. These helpers keep the three in step.
 */
import type { Authorization, ColSpan, Expression, FormDefinition, JsonSchema, Option, SubformLink, TableColumn, Transition, UIField } from "../../forms";

// ── field kinds ───────────────────────────────────────────────────────────────

export type FieldKind =
  | "text"
  | "textarea"
  | "number"
  | "integer"
  | "date"
  | "select"
  | "radio"
  | "multiselect"
  | "checkbox"
  | "image"
  | "images"
  | "file"
  | "files"
  | "table"
  | "reference"
  | "search"
  | "custom";

type KindSpec = { label: string; hint: string; component: string; schema: () => JsonSchema; ui?: Partial<UIField> };

export const FIELD_KINDS: Record<Exclude<FieldKind, "custom">, KindSpec> = {
  text: { label: "Short text", hint: "Names, codes, one line", component: "text", schema: () => ({ type: "string" }) },
  textarea: { label: "Long text", hint: "Notes and descriptions", component: "textarea", schema: () => ({ type: "string" }) },
  number: { label: "Number", hint: "Amounts, measurements", component: "number", schema: () => ({ type: "number" }) },
  integer: { label: "Whole number", hint: "Counts", component: "number", schema: () => ({ type: "integer" }) },
  date: { label: "Date", hint: "A calendar date", component: "date", schema: () => ({ type: "string", format: "date" }) },
  select: {
    label: "Dropdown",
    hint: "Pick one of many",
    component: "select",
    schema: () => ({ type: "string", enum: ["option-1", "option-2"] }),
    ui: { options: [{ value: "option-1", label: "Option 1" }, { value: "option-2", label: "Option 2" }] },
  },
  radio: {
    label: "Choice",
    hint: "Pick one of a few",
    component: "radio",
    schema: () => ({ type: "string", enum: ["yes", "no"] }),
    ui: { options: [{ value: "yes", label: "Yes" }, { value: "no", label: "No" }] },
  },
  multiselect: {
    label: "Checkboxes",
    hint: "Pick several",
    component: "multiselect",
    schema: () => ({ type: "array", items: { type: "string", enum: ["option-1", "option-2"] }, uniqueItems: true }),
    ui: { options: [{ value: "option-1", label: "Option 1" }, { value: "option-2", label: "Option 2" }] },
  },
  checkbox: { label: "Checkbox", hint: "Yes / no", component: "checkbox", schema: () => ({ type: "boolean" }) },
  image: { label: "Photo", hint: "One image", component: "image", schema: () => ({ type: "object" }) },
  images: {
    label: "Photos",
    hint: "Several images",
    component: "image",
    schema: () => ({ type: "array", items: { type: "object" }, maxItems: 5 }),
    ui: { props: { multiple: true } },
  },
  file: { label: "Document", hint: "One PDF or image", component: "file", schema: () => ({ type: "object" }) },
  files: {
    label: "Documents",
    hint: "Several PDFs or images",
    component: "file",
    schema: () => ({ type: "array", items: { type: "object" }, maxItems: 5 }),
    ui: { props: { multiple: true } },
  },
  table: {
    label: "Table",
    hint: "Repeating rows",
    component: "table",
    schema: () => ({
      type: "array",
      items: { type: "object", properties: { item: { type: "string", title: "Item" }, quantity: { type: "number", title: "Quantity" } } },
    }),
  },
  reference: {
    label: "Link to record",
    hint: "Another record of the same parent",
    component: "reference",
    schema: () => ({ type: "string", format: "uuid" }),
    ui: { props: { form: "", labelFields: [] } },
  },
  search: {
    label: "Search",
    hint: "Look a value up in a connection",
    component: "search",
    schema: () => ({ type: "string" }),
  },
};

export function kindOf(field: UIField, prop: JsonSchema | undefined): FieldKind {
  const component = field.component ?? "text";
  const type = prop?.type;
  const many = type === "array" || field.props?.multiple === true;
  if (component === "image") return many ? "images" : "image";
  if (component === "file") return many ? "files" : "file";
  if (component === "number") return type === "integer" ? "integer" : "number";
  if (component === "datetime") return "date";
  if (component in FIELD_KINDS && component !== "images" && component !== "files") return component as FieldKind;
  return "custom";
}

// ── basics ────────────────────────────────────────────────────────────────────

const clone = <T,>(value: T): T => structuredClone(value);

/** `Site name` -> `siteName`; a valid property name that is not taken yet. */
export function fieldName(label: string, taken: Iterable<string>): string {
  const words = label
    .normalize("NFKD")
    .replace(/[^\w\s]/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  let base = words.map((word, index) => (index ? word[0].toUpperCase() + word.slice(1).toLowerCase() : word.toLowerCase())).join("") || "field";
  if (/^\d/.test(base)) base = `f${base}`;
  const used = new Set(taken);
  let name = base;
  for (let n = 2; used.has(name); n += 1) name = `${base}${n}`;
  return name;
}

/** `Start review` -> `start-review`, as form ids and workflow actions are written. */
export const slug = (text: string) =>
  text
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 100);

export const properties = (spec: FormDefinition) => (spec.data.schema.properties ??= {});

/** Field names in the order the user sees them. */
export function fieldOrder(spec: FormDefinition): string[] {
  if (spec.ui.layout.type !== "grid" && spec.ui.steps.length) {
    const placed = spec.ui.steps.flatMap((step) => step.fields);
    return [...placed, ...spec.ui.fields.map((field) => field.name).filter((name) => !placed.includes(name))];
  }
  return spec.ui.fields.map((field) => field.name);
}

export type FieldView = { ui: UIField; prop: JsonSchema; required: boolean; kind: FieldKind };

/** What the person filling in reads: the field's label, else the schema title, else the key. */
export function labelOf(spec: FormDefinition, name: string): string {
  const field = getField(spec, name);
  return field?.ui.label || field?.prop.title || name;
}

export function getField(spec: FormDefinition, name: string): FieldView | undefined {
  const ui = spec.ui.fields.find((field) => field.name === name);
  if (!ui) return undefined;
  const prop = spec.data.schema.properties?.[name] ?? {};
  return { ui, prop, required: (spec.data.schema.required ?? []).includes(name), kind: kindOf(ui, prop) };
}

// ── field edits ───────────────────────────────────────────────────────────────

export function addField(spec: FormDefinition, kind: Exclude<FieldKind, "custom">, sectionId?: string): [FormDefinition, string] {
  const next = clone(spec);
  const definition = FIELD_KINDS[kind];
  const label = definition.label;
  const name = fieldName(label, Object.keys(properties(next)));
  properties(next)[name] = { ...definition.schema(), title: label };
  next.ui.fields.push({ name, component: definition.component, label, ...clone(definition.ui ?? {}) });
  if (next.ui.layout.type !== "grid") {
    const sections = next.ui.steps.filter(holdsFields);
    const section = sections.find((step) => step.id === sectionId) ?? sections.at(-1);
    if (section) section.fields.push(name);
  }
  return [next, name];
}

/** Sections that list fields — not the summary or a sub-form's records. */
export const holdsFields = (step: FormDefinition["ui"]["steps"][number]) => step.component !== "review" && step.component !== "subform";

export type FieldPatch = { ui?: Partial<UIField>; prop?: Partial<JsonSchema>; required?: boolean };

/** Undefined values remove the key, so an emptied input clears the setting. */
function assign<T extends object>(target: T, patch: Partial<T>) {
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined || value === "") delete (target as Record<string, unknown>)[key];
    else (target as Record<string, unknown>)[key] = value;
  }
}

export function patchField(spec: FormDefinition, name: string, patch: FieldPatch): FormDefinition {
  const next = clone(spec);
  const ui = next.ui.fields.find((field) => field.name === name);
  if (!ui) return spec;
  if (patch.ui) assign(ui, patch.ui);
  if (patch.prop) assign((properties(next)[name] ??= {}), patch.prop);
  if (patch.required !== undefined) {
    const required = new Set(next.data.schema.required ?? []);
    if (patch.required) required.add(name);
    else required.delete(name);
    next.data.schema.required = [...required];
  }
  return next;
}

/** Options of a select/radio are both its labels (ui) and what is valid (schema enum —
 * of the items, for the array a set of checkboxes holds). */
export function setOptions(spec: FormDefinition, name: string, options: Option[]): FormDefinition {
  const values = options.map((option) => option.value);
  const prop = spec.data.schema.properties?.[name];
  if (prop?.type === "array") return patchField(spec, name, { ui: { options }, prop: { items: { ...(prop.items ?? {}), enum: values } } });
  return patchField(spec, name, { ui: { options }, prop: { enum: values } });
}

export function changeKind(spec: FormDefinition, name: string, kind: Exclude<FieldKind, "custom">): FormDefinition {
  const definition = FIELD_KINDS[kind];
  const next = clone(spec);
  const ui = next.ui.fields.find((field) => field.name === name);
  if (!ui) return spec;
  const old = properties(next)[name] ?? {};
  properties(next)[name] = { ...definition.schema(), ...(old.title ? { title: old.title } : {}), ...(old.description ? { description: old.description } : {}) };
  ui.component = definition.component;
  delete ui.options;
  delete ui.columns;
  delete ui.dataSource;
  delete ui.lookup;
  ui.props = {};
  Object.assign(ui, clone(definition.ui ?? {}));
  return next;
}

/** Rewrites `{"field": old}` references inside expressions. */
function renameIn(value: unknown, from: string, to: string): unknown {
  if (Array.isArray(value)) return value.map((item) => renameIn(item, from, to));
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value)) {
      if (key === "field" && typeof item === "string" && (item === from || item.startsWith(`${from}.`))) out[key] = to + item.slice(from.length);
      else out[key] = renameIn(item, from, to);
    }
    return out;
  }
  return value;
}

export function renameField(spec: FormDefinition, from: string, to: string): FormDefinition {
  if (from === to || !to || properties(spec)[to]) return spec;
  const next = clone(spec);
  const props = properties(next);
  // Keep property order: rebuild the object with the new key in place.
  next.data.schema.properties = Object.fromEntries(Object.entries(props).map(([key, value]) => [key === from ? to : key, value]));
  next.data.schema.required = (next.data.schema.required ?? []).map((name) => (name === from ? to : name));
  next.ui.fields = next.ui.fields.map((field) => (field.name === from ? { ...field, name: to } : field));
  next.ui.steps = next.ui.steps.map((step) => ({ ...step, fields: step.fields.map((name) => (name === from ? to : name)) }));
  next.ui.fields = renameIn(next.ui.fields, from, to) as UIField[];
  next.rules = (renameIn(next.rules, from, to) as FormDefinition["rules"]).map((rule) => (rule.target === from ? { ...rule, target: to } : rule));
  next.workflow = renameIn(next.workflow, from, to) as FormDefinition["workflow"];
  next.permissions = renameIn(next.permissions, from, to) as FormDefinition["permissions"];
  return next;
}

export function removeField(spec: FormDefinition, name: string): FormDefinition {
  const next = clone(spec);
  delete properties(next)[name];
  next.data.schema.required = (next.data.schema.required ?? []).filter((item) => item !== name);
  next.ui.fields = next.ui.fields.filter((field) => field.name !== name);
  next.ui.steps = next.ui.steps.map((step) => ({ ...step, fields: step.fields.filter((item) => item !== name) }));
  next.rules = next.rules.filter((rule) => rule.target !== name);
  return next;
}

/** Moves a field one place up or down — within its section, or across sections at the edge. */
export function moveField(spec: FormDefinition, name: string, delta: -1 | 1): FormDefinition {
  const next = clone(spec);
  if (next.ui.layout.type === "grid" || !next.ui.steps.length) {
    const index = next.ui.fields.findIndex((field) => field.name === name);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= next.ui.fields.length) return spec;
    [next.ui.fields[index], next.ui.fields[target]] = [next.ui.fields[target], next.ui.fields[index]];
    return next;
  }
  const s = next.ui.steps.findIndex((step) => step.fields.includes(name));
  if (s < 0) return spec;
  const fields = next.ui.steps[s].fields;
  const index = fields.indexOf(name);
  const target = index + delta;
  if (target >= 0 && target < fields.length) {
    [fields[index], fields[target]] = [fields[target], fields[index]];
  } else {
    let t = s + delta;
    while (next.ui.steps[t] && !holdsFields(next.ui.steps[t])) t += delta;
    const other = next.ui.steps[t];
    if (!other) return spec;
    fields.splice(index, 1);
    if (delta < 0) other.fields.push(name);
    else other.fields.unshift(name);
  }
  return next;
}

export function moveToSection(spec: FormDefinition, name: string, sectionId: string): FormDefinition {
  const next = clone(spec);
  for (const step of next.ui.steps) step.fields = step.fields.filter((item) => item !== name);
  next.ui.steps.find((step) => step.id === sectionId)?.fields.push(name);
  return next;
}

// ── layout & sections ─────────────────────────────────────────────────────────

export function setLayout(spec: FormDefinition, type: "grid" | "stepper" | "tabs"): FormDefinition {
  const next = clone(spec);
  next.ui.layout.type = type;
  if (type !== "grid" && !next.ui.steps.length) {
    next.ui.steps = [{ id: "section-1", title: "Section 1", fields: next.ui.fields.map((field) => field.name) }];
    let withLinks = next;
    for (const link of subformsOf(next)) withLinks = setSubformStep(withLinks, link.id, true);
    return withLinks;
  }
  if (type === "grid") {
    // A plain form shows fields in the order the sections had them.
    const order = fieldOrder(spec);
    next.ui.fields.sort((a, b) => order.indexOf(a.name) - order.indexOf(b.name));
    next.ui.steps = [];
  }
  return next;
}

export function addSection(spec: FormDefinition, title = "New section"): FormDefinition {
  const next = clone(spec);
  const taken = new Set(next.ui.steps.map((step) => step.id));
  let id = slug(title) || "section";
  for (let n = 2; taken.has(id); n += 1) id = `${slug(title) || "section"}-${n}`;
  next.ui.steps.push({ id, title, fields: [] });
  return next;
}

export function patchSection(spec: FormDefinition, id: string, patch: { title?: string; description?: string; component?: string | null }): FormDefinition {
  const next = clone(spec);
  const step = next.ui.steps.find((item) => item.id === id);
  if (step) assign(step, patch);
  return next;
}

/** A removed section's fields move to its neighbour; the last section cannot go. */
export function removeSection(spec: FormDefinition, id: string): FormDefinition {
  if (spec.ui.steps.length < 2) return spec;
  const next = clone(spec);
  const index = next.ui.steps.findIndex((step) => step.id === id);
  if (index < 0) return spec;
  const [removed] = next.ui.steps.splice(index, 1);
  next.ui.steps[Math.max(0, index - 1)].fields.push(...removed.fields);
  return next;
}

export function moveSection(spec: FormDefinition, id: string, delta: -1 | 1): FormDefinition {
  const next = clone(spec);
  const index = next.ui.steps.findIndex((step) => step.id === id);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= next.ui.steps.length) return spec;
  [next.ui.steps[index], next.ui.steps[target]] = [next.ui.steps[target], next.ui.steps[index]];
  return next;
}

// ── table columns ─────────────────────────────────────────────────────────────

export type ColumnKind = "text" | "textarea" | "number" | "integer" | "date" | "select" | "checkbox" | "reference";

export const COLUMN_KINDS: Record<ColumnKind, { label: string; component: string; schema: () => JsonSchema }> = {
  text: { label: "Text", component: "text", schema: () => ({ type: "string" }) },
  textarea: { label: "Long text", component: "textarea", schema: () => ({ type: "string" }) },
  number: { label: "Number", component: "number", schema: () => ({ type: "number" }) },
  integer: { label: "Whole number", component: "number", schema: () => ({ type: "integer" }) },
  date: { label: "Date", component: "date", schema: () => ({ type: "string", format: "date" }) },
  select: { label: "Dropdown", component: "select", schema: () => ({ type: "string", enum: ["option-1", "option-2"] }) },
  checkbox: { label: "Yes / no", component: "checkbox", schema: () => ({ type: "boolean" }) },
  reference: { label: "Link to record", component: "reference", schema: () => ({ type: "string", format: "uuid" }) },
};

/** A table column as the builder edits it: its key, row-schema property, UI settings and whether a row needs it. */
export type ColumnView = { key: string; schema: JsonSchema; ui: TableColumn; required: boolean; kind: ColumnKind };

export function columnKind(ui: TableColumn | undefined, schema: JsonSchema): ColumnKind {
  if (ui?.component === "reference") return "reference";
  if (ui?.component === "textarea") return "textarea";
  if (ui?.component === "checkbox" || schema.type === "boolean") return "checkbox";
  if (ui?.component === "select" || ui?.component === "radio" || schema.enum) return "select";
  if (schema.type === "integer") return "integer";
  if (schema.type === "number") return "number";
  if (schema.format === "date") return "date";
  return "text";
}

/** The columns of a table field, in order: the row schema's properties with their UI settings. */
export function getColumns(spec: FormDefinition, name: string): ColumnView[] {
  const field = getField(spec, name);
  if (!field) return [];
  const items = field.prop.items ?? {};
  const required = new Set(items.required ?? []);
  const uiColumns = field.ui.columns ?? [];
  const keys = [...uiColumns.map((column) => column.name), ...Object.keys(items.properties ?? {})].filter(
    (key, index, all) => all.indexOf(key) === index && items.properties?.[key],
  );
  return keys.map((key) => {
    const schema = items.properties![key];
    const ui = uiColumns.find((column) => column.name === key) ?? { name: key };
    return { key, schema, ui, required: required.has(key), kind: columnKind(ui, schema) };
  });
}

/** Write a table's columns back: row schema (properties, required) and `ui.columns`, in step. */
export function setColumns(spec: FormDefinition, name: string, columns: ColumnView[]): FormDefinition {
  const field = getField(spec, name);
  if (!field) return spec;
  const items = field.prop.items ?? { type: "object" };
  return patchField(spec, name, {
    prop: {
      items: {
        ...items,
        type: "object",
        properties: Object.fromEntries(columns.map((column) => [column.key, column.schema])),
        required: columns.filter((column) => column.required).map((column) => column.key),
      },
    },
    ui: { columns: columns.map((column) => ({ ...column.ui, name: column.key })) },
  });
}

export function newColumn(taken: string[], kind: ColumnKind = "text"): ColumnView {
  const label = `Column ${taken.length + 1}`;
  const key = fieldName(label, taken);
  return changeColumnKind({ key, schema: { title: label }, ui: { name: key }, required: false, kind: "text" }, kind);
}

export function changeColumnKind(column: ColumnView, kind: ColumnKind): ColumnView {
  const definition = COLUMN_KINDS[kind];
  const ui: TableColumn = { name: column.key, component: definition.component, ...(column.ui.label ? { label: column.ui.label } : {}) };
  if (kind === "select") ui.options = [{ value: "option-1", label: "Option 1" }, { value: "option-2", label: "Option 2" }];
  if (kind === "reference") ui.props = { form: "", labelFields: [] };
  return { ...column, kind, ui, schema: { ...definition.schema(), ...(column.schema.title ? { title: column.schema.title } : {}) } };
}

// ── sub-forms ─────────────────────────────────────────────────────────────────

export const subformsOf = (spec: FormDefinition): SubformLink[] => spec.subforms ?? [];

/** The section that shows a link's records, if it has one of its own. */
export const subformStep = (spec: FormDefinition, id: string) =>
  spec.ui.steps.find((step) => step.component === "subform" && step.subform === id);

function stepId(spec: FormDefinition, title: string): string {
  const taken = new Set(spec.ui.steps.map((step) => step.id));
  const base = slug(title) || "records";
  let id = base;
  for (let n = 2; taken.has(id); n += 1) id = `${base}-${n}`;
  return id;
}

/** Link the records of form `form` to this one; in a stepped form they get a step of their own (before the summary). */
export function addSubform(spec: FormDefinition, form = "", label = "Related records"): [FormDefinition, string] {
  const next = clone(spec);
  const links = (next.subforms ??= []);
  const id = fieldName(label, links.map((link) => link.id));
  links.push({ id, form, label, columns: [] });
  return [next.ui.layout.type === "grid" ? next : setSubformStep(next, id, true), id];
}

export function patchSubform(spec: FormDefinition, id: string, patch: Partial<SubformLink>): FormDefinition {
  const next = clone(spec);
  const link = next.subforms?.find((item) => item.id === id);
  if (!link) return spec;
  assign(link, patch);
  // Its step is titled after it.
  const step = subformStep(next, id);
  if (step && patch.label !== undefined) step.title = patch.label;
  return next;
}

export function removeSubform(spec: FormDefinition, id: string): FormDefinition {
  const next = clone(spec);
  next.subforms = (next.subforms ?? []).filter((link) => link.id !== id);
  next.ui.steps = next.ui.steps.filter((step) => !(step.component === "subform" && step.subform === id));
  return next;
}

export function moveSubform(spec: FormDefinition, id: string, delta: -1 | 1): FormDefinition {
  const next = clone(spec);
  const links = next.subforms ?? [];
  const index = links.findIndex((link) => link.id === id);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= links.length) return spec;
  [links[index], links[target]] = [links[target], links[index]];
  return next;
}

/** Give a link a step of its own, or take it away (its records then follow the other sections). */
export function setSubformStep(spec: FormDefinition, id: string, asStep: boolean): FormDefinition {
  const link = spec.subforms?.find((item) => item.id === id);
  if (!link || Boolean(subformStep(spec, id)) === asStep) return spec;
  const next = clone(spec);
  if (!asStep) {
    next.ui.steps = next.ui.steps.filter((step) => !(step.component === "subform" && step.subform === id));
    return next;
  }
  const title = link.label || "Related records";
  const step = { id: stepId(next, title), title, component: "subform", subform: id, fields: [] };
  const review = next.ui.steps.findIndex((item) => item.component === "review");
  if (review >= 0) next.ui.steps.splice(review, 0, step);
  else next.ui.steps.push(step);
  return next;
}

// ── widths ────────────────────────────────────────────────────────────────────

export const WIDTHS: { id: string; label: string; colSpan: ColSpan }[] = [
  { id: "full", label: "Full", colSpan: 12 },
  { id: "half", label: "½", colSpan: { xs: 12, md: 6 } },
  { id: "third", label: "⅓", colSpan: { xs: 12, md: 4 } },
  { id: "two-thirds", label: "⅔", colSpan: { xs: 12, md: 8 } },
];

export function widthOf(colSpan: ColSpan | undefined): string {
  if (colSpan === undefined || colSpan === null || colSpan === 12) return "full";
  const md = typeof colSpan === "number" ? colSpan : (colSpan.md ?? colSpan.sm ?? colSpan.lg ?? colSpan.xs);
  return { 6: "half", 4: "third", 8: "two-thirds" }[md ?? 12] ?? "full";
}

// ── simple conditions ("show only when …") ────────────────────────────────────

export type SimpleCondition = { field: string; op: "eq" | "ne" | "filled" | "empty"; value?: unknown };

export function toExpression(condition: SimpleCondition | null): Expression | undefined {
  if (!condition || !condition.field) return undefined;
  if (condition.op === "filled") return { field: condition.field, empty: false };
  if (condition.op === "empty") return { field: condition.field, empty: true };
  return { field: condition.field, [condition.op]: condition.value ?? null };
}

/** The builder's reading of an expression, or `null` when it is something richer (edit in JSON). */
export function fromExpression(expression: Expression): SimpleCondition | null | "custom" {
  if (expression === undefined || expression === null) return null;
  if (typeof expression !== "object" || Array.isArray(expression)) return "custom";
  const { field, ...rest } = expression as Record<string, unknown>;
  const keys = Object.keys(rest);
  if (typeof field !== "string" || keys.length !== 1) return "custom";
  const [key] = keys;
  if (key === "empty") return { field, op: rest.empty ? "empty" : "filled" };
  if (key === "notEmpty") return { field, op: "filled" };
  if (key === "eq" || key === "equals") return { field, op: "eq", value: rest[key] };
  if (key === "ne" || key === "neq" || key === "notEquals") return { field, op: "ne", value: rest[key] };
  return "custom";
}

// ── who may do something ──────────────────────────────────────────────────────

/** The part of an `Authorization` the builder edits: anyone matching one of these. */
export type Audience = { roles: string[]; groups: string[]; users: string[]; owner: boolean };

export const emptyAudience = (): Audience => ({ roles: [], groups: [], users: [], owner: false });
export const isEmptyAudience = (audience: Audience) =>
  !audience.roles.length && !audience.groups.length && !audience.users.length && !audience.owner;

/** `null` when the authorization uses something the builder cannot show (edit in JSON). */
export function toAudience(authorization: Authorization | null | undefined): Audience | null {
  const audience = emptyAudience();
  if (!authorization) return audience;
  const nodes = authorization.any ?? [authorization];
  if (authorization.any && Object.keys(authorization).some((key) => key !== "any" && (authorization as Record<string, unknown>)[key] != null)) return null;
  for (const node of nodes) {
    const keys = Object.entries(node).filter(([, value]) => value !== null && value !== undefined).map(([key]) => key);
    if (keys.length !== 1) return null;
    const [key] = keys;
    if (key === "role" && node.role) audience.roles.push(node.role);
    else if (key === "roles" && node.roles) audience.roles.push(...node.roles);
    else if (key === "group" && node.group) audience.groups.push(node.group);
    else if (key === "groups" && node.groups) audience.groups.push(...node.groups);
    else if (key === "user" && node.user) audience.users.push(node.user);
    else if (key === "users" && node.users) audience.users.push(...node.users);
    else if (key === "owner" && node.owner === true) audience.owner = true;
    else return null;
  }
  return audience;
}

export function fromAudience(audience: Audience): Authorization | null {
  const nodes: Authorization[] = [];
  if (audience.roles.length) nodes.push({ roles: [...audience.roles] });
  if (audience.groups.length) nodes.push({ groups: [...audience.groups] });
  if (audience.users.length) nodes.push({ users: [...audience.users] });
  if (audience.owner) nodes.push({ owner: true });
  if (!nodes.length) return null;
  return nodes.length === 1 ? nodes[0] : { any: nodes };
}

// ── workflow ──────────────────────────────────────────────────────────────────

export const transitionSources = (transition: Transition) => (Array.isArray(transition.from) ? transition.from : [transition.from]);

export function renameState(spec: FormDefinition, from: string, to: string): FormDefinition {
  const name = slug(to);
  if (!name || name === from || spec.workflow.states.includes(name)) return spec;
  const next = clone(spec);
  const swap = (state: string) => (state === from ? name : state);
  next.workflow.states = next.workflow.states.map(swap);
  next.workflow.initial = swap(next.workflow.initial);
  next.workflow.editableStates = (next.workflow.editableStates ?? []).map(swap);
  next.workflow.transitions = next.workflow.transitions.map((transition) => ({
    ...transition,
    from: Array.isArray(transition.from) ? transition.from.map(swap) : swap(transition.from),
    to: swap(transition.to),
  }));
  return next;
}

export function removeState(spec: FormDefinition, state: string): FormDefinition {
  if (state === spec.workflow.initial) return spec;
  const next = clone(spec);
  next.workflow.states = next.workflow.states.filter((item) => item !== state);
  next.workflow.editableStates = (next.workflow.editableStates ?? []).filter((item) => item !== state);
  next.workflow.transitions = next.workflow.transitions
    .map((transition) => ({ ...transition, from: transitionSources(transition).filter((item) => item !== state) }))
    .filter((transition) => transition.to !== state && transition.from.length > 0);
  return next;
}

export type WorkflowPreset = { id: string; label: string; description: string; workflow: () => FormDefinition["workflow"] };

const supervisors: Authorization = { roles: ["supervisor"] };

export const WORKFLOW_PRESETS: WorkflowPreset[] = [
  {
    id: "submit",
    label: "Submit only",
    description: "Filled in, then submitted. No review.",
    workflow: () => ({
      states: ["draft", "submitted"],
      initial: "draft",
      editableStates: ["draft"],
      transitions: [{ from: "draft", to: "submitted", action: "submit", label: "Submit" }],
    }),
  },
  {
    id: "review",
    label: "Review & approve",
    description: "Submitted, then approved or sent back by a reviewer.",
    workflow: () => ({
      states: ["draft", "submitted", "approved", "rejected"],
      initial: "draft",
      editableStates: ["draft"],
      transitions: [
        { from: "draft", to: "submitted", action: "submit", label: "Submit" },
        { from: "submitted", to: "approved", action: "approve", label: "Approve", authorization: supervisors },
        { from: "submitted", to: "rejected", action: "reject", label: "Send back", requireComment: true, authorization: supervisors },
        { from: "rejected", to: "draft", action: "reopen", label: "Reopen", authorization: { owner: true } },
      ],
    }),
  },
  {
    id: "two-level",
    label: "Two-level approval",
    description: "A reviewer verifies, then an approver signs off.",
    workflow: () => ({
      states: ["draft", "submitted", "verified", "approved", "rejected"],
      initial: "draft",
      editableStates: ["draft"],
      transitions: [
        { from: "draft", to: "submitted", action: "submit", label: "Submit" },
        { from: "submitted", to: "verified", action: "verify", label: "Verify", authorization: supervisors },
        { from: "verified", to: "approved", action: "approve", label: "Approve", authorization: { roles: ["admin"] } },
        { from: ["submitted", "verified"], to: "rejected", action: "reject", label: "Send back", requireComment: true, authorization: { roles: ["supervisor", "admin"] } },
        { from: "rejected", to: "draft", action: "reopen", label: "Reopen", authorization: { owner: true } },
      ],
    }),
  },
];

/** Apply a preset, dropping per-action permissions that no longer have an action. */
export function applyPreset(spec: FormDefinition, preset: WorkflowPreset): FormDefinition {
  const next = clone(spec);
  next.workflow = { ...next.workflow, ...preset.workflow() };
  const actions = new Set(next.workflow.transitions.map((transition) => transition.action));
  next.permissions.transitions = Object.fromEntries(Object.entries(next.permissions.transitions ?? {}).filter(([action]) => actions.has(action)));
  return next;
}

// ── new forms ─────────────────────────────────────────────────────────────────

export type Template = { id: string; label: string; description: string; build: () => FormDefinition };

const base = (): FormDefinition => ({
  id: "",
  formEngine: "1.0",
  metadata: { name: "", description: "", category: "", tags: [] },
  data: { schema: { type: "object", properties: {}, required: [] } },
  ui: { layout: { type: "grid", columns: 12, gap: 4 }, fields: [], steps: [] },
  rules: [],
  workflow: WORKFLOW_PRESETS[0].workflow(),
  permissions: {},
  dataSources: {},
});

const PATIENT_PROFILE: Template = {
  id: "patient-profile",
  label: "Profile with sub-forms",
  description:
    "A person's profile as the first step, then steps for linked records (lab requests, results, medications). Create each sub-form from its step.",
  build: () => {
    const spec = base();
    spec.metadata = { name: "Patient profile", description: "A patient and the records that belong to them.", category: "clinical", tags: ["patient"] };
    spec.data.schema = {
      type: "object",
      properties: {
        firstName: { type: "string", title: "First name", minLength: 2 },
        lastName: { type: "string", title: "Last name", minLength: 2 },
        sex: { type: "string", title: "Sex", enum: ["female", "male"] },
        dateOfBirth: { type: "string", format: "date", title: "Date of birth" },
        phone: { type: "string", title: "Phone" },
        allergies: {
          type: "array",
          title: "Known allergies",
          items: {
            type: "object",
            properties: { allergen: { type: "string", title: "Allergen" }, reaction: { type: "string", title: "Reaction" } },
            required: ["allergen"],
          },
        },
      },
      required: ["firstName", "lastName", "sex"],
    };
    spec.ui = {
      layout: { type: "stepper", columns: 12, gap: 4 },
      steps: [
        { id: "profile", title: "Profile", fields: ["firstName", "lastName", "sex", "dateOfBirth", "phone", "allergies"] },
        { id: "review", title: "Review", component: "review", fields: [] },
      ],
      fields: [
        { name: "firstName", component: "text", colSpan: { xs: 12, md: 6 } },
        { name: "lastName", component: "text", colSpan: { xs: 12, md: 6 } },
        { name: "sex", component: "radio", colSpan: { xs: 12, md: 4 }, options: [{ value: "female", label: "Female" }, { value: "male", label: "Male" }] },
        { name: "dateOfBirth", component: "date", colSpan: { xs: 12, md: 4 } },
        { name: "phone", component: "text", colSpan: { xs: 12, md: 4 } },
        { name: "allergies", component: "table", props: { editMode: "dialog" } },
      ],
    };
    spec.workflow = WORKFLOW_PRESETS[0].workflow();
    let next = spec;
    for (const label of ["Lab requests", "Lab results", "Medications"]) next = addSubform(next, "", label)[0];
    return next;
  },
};
export const TEMPLATES: Template[] = [
  {
    id: "blank",
    label: "Blank form",
    description: "Start from nothing: add fields, then decide who fills it in and who reviews it.",
    build: () => {
      const spec = base();
      spec.metadata.name = "Untitled form";
      return addField(spec, "text")[0];
    },
  },
  {
    id: "site-assessment",
    label: "Infrastructure site assessment",
    description: "Sections for location, condition and photos, with review and approval.",
    build: () => {
      const spec = base();
      spec.metadata = { name: "Site assessment", description: "Condition of a facility or asset, with photos.", category: "infrastructure", tags: ["assessment"] };
      spec.data.schema = {
        type: "object",
        properties: {
          siteName: { type: "string", title: "Site name", minLength: 2 },
          assetType: { type: "string", title: "Asset type", enum: ["health-facility", "school", "water-point", "road", "power"] },
          district: { type: "string", title: "District" },
          latitude: { type: "number", title: "Latitude", minimum: -90, maximum: 90 },
          longitude: { type: "number", title: "Longitude", minimum: -180, maximum: 180 },
          visitDate: { type: "string", format: "date", title: "Date of visit" },
          functional: { type: "string", title: "Is it functional?", enum: ["yes", "partly", "no"] },
          condition: { type: "integer", title: "Condition score (1–5)", minimum: 1, maximum: 5 },
          issues: { type: "string", title: "Issues found" },
          estimatedCost: { type: "number", title: "Estimated repair cost", minimum: 0 },
          photos: { type: "array", title: "Photos", items: { type: "object" }, maxItems: 5 },
        },
        required: ["siteName", "assetType", "district", "visitDate", "functional"],
      };
      spec.ui = {
        layout: { type: "stepper", columns: 12, gap: 4 },
        steps: [
          { id: "site", title: "Site", fields: ["siteName", "assetType", "district", "latitude", "longitude", "visitDate"] },
          { id: "condition", title: "Condition", fields: ["functional", "condition", "issues", "estimatedCost"] },
          { id: "evidence", title: "Photos", fields: ["photos"] },
        ],
        fields: [
          { name: "siteName", component: "text", colSpan: { xs: 12, md: 8 } },
          {
            name: "assetType",
            component: "select",
            colSpan: { xs: 12, md: 4 },
            options: [
              { value: "health-facility", label: "Health facility" },
              { value: "school", label: "School" },
              { value: "water-point", label: "Water point" },
              { value: "road", label: "Road" },
              { value: "power", label: "Power" },
            ],
          },
          { name: "district", component: "text", colSpan: { xs: 12, md: 6 } },
          { name: "visitDate", component: "date", colSpan: { xs: 12, md: 6 } },
          { name: "latitude", component: "number", colSpan: { xs: 12, md: 6 } },
          { name: "longitude", component: "number", colSpan: { xs: 12, md: 6 } },
          {
            name: "functional",
            component: "radio",
            options: [{ value: "yes", label: "Yes" }, { value: "partly", label: "Partly" }, { value: "no", label: "No" }],
          },
          { name: "condition", component: "number", colSpan: { xs: 12, md: 6 } },
          { name: "issues", component: "textarea", visibleWhen: { field: "functional", ne: "yes" } },
          { name: "estimatedCost", component: "number", colSpan: { xs: 12, md: 6 }, visibleWhen: { field: "functional", ne: "yes" } },
          { name: "photos", component: "image", props: { multiple: true } },
        ],
      };
      spec.workflow = WORKFLOW_PRESETS[1].workflow();
      return spec;
    },
  },
  PATIENT_PROFILE,
];

/** Problems worth fixing before saving; the server checks everything else. */
export function checkSpec(spec: FormDefinition): string[] {
  const problems: string[] = [];
  if (!spec.metadata.name.trim()) problems.push("Give the form a name.");
  if (!/^[a-z0-9][a-z0-9_-]{0,99}$/.test(spec.id)) problems.push("The form id must be lowercase letters, digits, - or _.");
  if (!spec.ui.fields.length) problems.push("Add at least one field.");
  for (const field of spec.ui.fields) {
    const view = getField(spec, field.name);
    if ((view?.kind === "select" || view?.kind === "radio" || view?.kind === "multiselect") && !(field.options ?? []).length) problems.push(`"${labelOf(spec, field.name)}" needs options.`);
    if (view?.kind === "reference" && !field.props?.form) problems.push(`"${labelOf(spec, field.name)}" needs the form it links to.`);
    for (const column of field.columns ?? []) {
      if (column.component === "reference" && !column.props?.form) problems.push(`Column "${column.label ?? column.name}" of "${labelOf(spec, field.name)}" needs the form it links to.`);
    }
  }
  for (const link of subformsOf(spec)) {
    if (!link.form) problems.push(`Sub-form "${link.label || link.id}" needs a form.`);
    else if (link.form === spec.id) problems.push(`Sub-form "${link.label || link.id}" cannot be this form itself.`);
  }
  if (spec.ui.layout.type !== "grid") {
    const empty = spec.ui.steps.filter((step) => !step.fields.length && holdsFields(step));
    if (empty.length) problems.push(`Section "${empty[0].title ?? empty[0].id}" has no fields.`);
  }
  return problems;
}
