import { useController } from "react-hook-form";
import { inputClass, optionLabel, useFormRuntime, type FieldComponentProps } from "../context";
import { getPath, isEmpty } from "../expressions";
import { useInstances, useRuntime } from "../queries";
import type { FormInstance, Option, RuntimeForm, TableColumn, UIField } from "../types";

const labelFieldsOf = (field: UIField | TableColumn): string[] =>
  Array.isArray(field.props?.labelFields) ? (field.props.labelFields as unknown[]).map(String) : [];

/** How a record reads in a list: its label fields (option labels where they have them), else its date. */
export function recordLabel(instance: FormInstance, fields: string[], definition?: RuntimeForm): string {
  const parts = fields
    .map((name) => {
      const value = getPath(instance.data, name);
      if (isEmpty(value)) return null;
      const option = definition?.ui.fields.find((field) => field.name === name)?.options?.find((item) => item.value === value);
      return option ? optionLabel(option) : String(value);
    })
    .filter((part): part is string => part !== null);
  return parts.join(" · ") || `Record of ${new Date(instance.createdAt).toLocaleDateString()}`;
}

/**
 * The records a `reference` field can link to: instances of `props.form` that belong
 * to the same parent as the record being filled in (the lab requests of this patient).
 */
export function useReferenceOptions(field: UIField | TableColumn): { options: Option[]; isLoading: boolean; scoped: boolean } {
  const { parentId } = useFormRuntime();
  const form = typeof field.props?.form === "string" ? field.props.form : "";
  const enabled = Boolean(form && parentId);
  const records = useInstances(form, { parentId, limit: 200 }, { enabled });
  const target = useRuntime(form, { mode: "view", parentId }, { enabled });
  const labelFields = labelFieldsOf(field);
  const options = (records.data?.items ?? []).map((instance) => ({
    value: instance.id,
    label: recordLabel(instance, labelFields, target.data),
  }));
  return { options, isLoading: enabled && records.isLoading, scoped: enabled };
}

/** A link to another record of the same parent, picked from a list. */
export function ReferenceField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  const { options, isLoading, scoped } = useReferenceOptions(props.field);
  const value = typeof field.value === "string" ? field.value : "";
  return (
    <select
      id={props.id}
      aria-invalid={props.invalid}
      aria-describedby={props.invalid ? `${props.id}-error` : undefined}
      aria-label={props.compact ? props.label : undefined}
      className={inputClass}
      name={field.name}
      ref={field.ref}
      value={value}
      onChange={(event) => field.onChange(event.target.value || undefined)}
      onBlur={field.onBlur}
      disabled={props.readOnly || !scoped}
    >
      <option value="">{isLoading ? "Loading…" : !scoped ? "Nothing to link to yet" : (props.field.placeholder ?? "None")}</option>
      {value && !options.some((option) => option.value === value) && <option value={value}>{isLoading ? "…" : "A record that is no longer listed"}</option>}
      {options.map((option) => (
        <option key={String(option.value)} value={String(option.value)}>
          {option.label}
        </option>
      ))}
    </select>
  );
}

/** A linked record's label, for read-only display. */
export function ReferenceLabel({ field, value }: { field: UIField | TableColumn; value: unknown }) {
  const { options, isLoading } = useReferenceOptions(field);
  const match = options.find((option) => option.value === value);
  if (match) return <>{match.label}</>;
  return <span className="text-slate-500">{isLoading ? "…" : "Linked record"}</span>;
}
