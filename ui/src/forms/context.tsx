import { createContext, useContext, type ComponentType } from "react";
import type { JsonSchema, Option, RuntimeForm, SubformLink, TableColumn, UIField } from "./types";

/** What a field component receives. It reads and writes its value with `useController({ name })`. */
export type FieldComponentProps = {
  field: UIField | TableColumn;
  /** Path of the value in the form data, e.g. `firstName` or `contacts.2.phone`. */
  name: string;
  /** The JSON Schema of this value. */
  schema: JsonSchema;
  id: string;
  label: string;
  readOnly: boolean;
  invalid: boolean;
  /** Inside a table cell: render the control alone, without chrome. */
  compact?: boolean;
};

export type ComponentRegistry = Record<string, ComponentType<FieldComponentProps>>;

export type FormRuntime = {
  definition: RuntimeForm;
  /** The whole form is read-only (view mode, or the user may not edit). */
  readOnly: boolean;
  hidden: ReadonlySet<string>;
  suggestions: Record<string, unknown>;
  components: ComponentRegistry;
  fields: ReadonlyMap<string, UIField>;
  /** The saved instance being filled in; absent until the first save. */
  instanceId?: string;
  /** The instance this record belongs to: the scope of its `reference` fields. */
  parentId?: string;
  /** Save the form as a draft (validating types only) — offered before adding sub-form records. */
  saveDraft?: () => Promise<void>;
  subforms: SubformLink[];
};

const FormRuntimeContext = createContext<FormRuntime | null>(null);
export const FormRuntimeProvider = FormRuntimeContext.Provider;

export function useFormRuntime(): FormRuntime {
  const runtime = useContext(FormRuntimeContext);
  if (!runtime) throw new Error("Form fields must be rendered inside <FormRenderer>");
  return runtime;
}

/** The JSON Schema at a data path (`contacts.0.phone` -> the phone property of a contact). */
export function schemaAt(schema: JsonSchema, path: string): JsonSchema {
  let node: JsonSchema | undefined = schema;
  for (const part of path.split(".")) {
    if (!node) break;
    node = /^\d+$/.test(part) ? node.items : node.properties?.[part];
  }
  return node ?? {};
}

/** The component a table column uses: its own, else the one that suits its schema. */
export function columnComponent(column: TableColumn, schema: JsonSchema): string {
  if (column.component) return column.component;
  if (schema.enum) return "select";
  if (schema.type === "boolean") return "checkbox";
  if (schema.type === "number" || schema.type === "integer") return "number";
  return "text";
}

export function humanize(name: string): string {
  const words = name.split(".").pop()!.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/[_-]+/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1).toLowerCase();
}

export const labelOf = (field: UIField | TableColumn, schema: JsonSchema): string =>
  field.label || schema.title || humanize(field.name);

export const optionLabel = (option: Option): string => option.label ?? String(option.value ?? "");

export const inputClass =
  "block w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-xs " +
  "placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-200 " +
  "disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500 " +
  "aria-[invalid=true]:border-red-500 aria-[invalid=true]:focus:ring-red-200";

export const buttonClass =
  "inline-flex items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-4 py-2 text-sm " +
  "font-medium text-slate-700 shadow-xs hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-200 " +
  "disabled:cursor-not-allowed disabled:opacity-50";

export const primaryButtonClass =
  "inline-flex items-center justify-center gap-2 rounded-md border border-indigo-600 bg-indigo-600 px-4 py-2 text-sm " +
  "font-medium text-white shadow-xs hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-300 " +
  "disabled:cursor-not-allowed disabled:opacity-50";
