import type { ComponentRegistry } from "./context";
import { ImageUploadField } from "./fields/ImageUpload";
import { CheckboxField, DateField, MultiSelectField, NumberField, RadioField, SelectField, TextAreaField, TextField } from "./fields/inputs";
import { ReferenceField } from "./fields/ReferenceField";
import { SearchField } from "./fields/SearchField";
import { TableField } from "./fields/TableField";

/**
 * `component` name in the form definition -> the React component that renders it.
 * The definition only says "select"; what a select looks like is decided here, so
 * the UI can change without touching a single stored form.
 */
export const defaultComponents: ComponentRegistry = {
  text: TextField,
  textarea: TextAreaField,
  number: NumberField,
  date: DateField,
  datetime: DateField,
  select: SelectField,
  radio: RadioField,
  multiselect: MultiSelectField,
  checkbox: CheckboxField,
  image: ImageUploadField,
  file: ImageUploadField,
  table: TableField,
  reference: ReferenceField,
  search: SearchField,
};

/** Components that draw their own label. */
export const selfLabelled = new Set<string>(["checkbox"]);

/** Add or replace components for every form rendered afterwards. */
export function registerComponent(name: string, component: ComponentRegistry[string], options: { selfLabelled?: boolean } = {}) {
  defaultComponents[name] = component;
  if (options.selfLabelled) selfLabelled.add(name);
}
