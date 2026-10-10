import { useEffect, useState } from "react";
import { useController } from "react-hook-form";
import { inputClass, optionLabel, type FieldComponentProps } from "../context";
import { deepEqual } from "../expressions";
import { RemoteCheck } from "./SearchField";
import { useOptions } from "./useOptions";

const aria = ({ id, invalid, compact, label }: FieldComponentProps) => ({
  id,
  "aria-invalid": invalid,
  "aria-describedby": invalid ? `${id}-error` : undefined,
  "aria-label": compact ? label : undefined,
});

export function TextField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  const type = typeof props.field.props?.type === "string" ? props.field.props.type : "text";
  const lookup = "lookup" in props.field && props.field.lookup?.type === "connection" ? props.field.lookup : null;
  const input = (
    <input
      {...aria(props)}
      type={type}
      className={inputClass}
      name={field.name}
      ref={field.ref}
      value={(field.value as string | undefined) ?? ""}
      onChange={(event) => field.onChange(event.target.value)}
      onBlur={field.onBlur}
      disabled={props.readOnly}
      placeholder={props.field.placeholder ?? undefined}
      maxLength={props.schema.maxLength}
    />
  );
  if (!lookup || props.readOnly) return input;
  return (
    <>
      {input}
      <RemoteCheck source={lookup} value={field.value} />
    </>
  );
}

export function TextAreaField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  const rows = typeof props.field.props?.rows === "number" ? props.field.props.rows : 4;
  return (
    <textarea
      {...aria(props)}
      className={inputClass}
      rows={rows}
      name={field.name}
      ref={field.ref}
      value={(field.value as string | undefined) ?? ""}
      onChange={(event) => field.onChange(event.target.value)}
      onBlur={field.onBlur}
      disabled={props.readOnly}
      placeholder={props.field.placeholder ?? undefined}
    />
  );
}

const asText = (value: unknown) => (typeof value === "number" && Number.isFinite(value) ? String(value) : "");
const asNumber = (text: string) => (text.trim() === "" || Number.isNaN(Number(text)) ? undefined : Number(text));

export function NumberField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  // The text is kept apart from the number so that "1." or "-" can be typed.
  const [text, setText] = useState(asText(field.value));
  useEffect(() => {
    setText((current) => (asNumber(current) === (field.value ?? undefined) ? current : asText(field.value)));
  }, [field.value]);
  return (
    <input
      {...aria(props)}
      type="number"
      inputMode={props.schema.type === "integer" ? "numeric" : "decimal"}
      step={props.schema.type === "integer" ? 1 : "any"}
      min={props.schema.minimum}
      max={props.schema.maximum}
      className={inputClass}
      name={field.name}
      ref={field.ref}
      value={text}
      onChange={(event) => {
        setText(event.target.value);
        field.onChange(asNumber(event.target.value));
      }}
      onBlur={field.onBlur}
      disabled={props.readOnly}
      placeholder={props.field.placeholder ?? undefined}
    />
  );
}

export function DateField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  return (
    <input
      {...aria(props)}
      type={props.schema.format === "date-time" ? "datetime-local" : "date"}
      className={inputClass}
      name={field.name}
      ref={field.ref}
      value={(field.value as string | undefined) ?? ""}
      onChange={(event) => field.onChange(event.target.value || undefined)}
      onBlur={field.onBlur}
      disabled={props.readOnly}
    />
  );
}

export function SelectField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  const { options, isLoading } = useOptions(props.field, props.schema);
  // Option values can be numbers or booleans; the <option> carries its index.
  const selected = options.findIndex((option) => deepEqual(option.value, field.value));
  return (
    <select
      {...aria(props)}
      className={inputClass}
      name={field.name}
      ref={field.ref}
      value={selected >= 0 ? String(selected) : ""}
      onChange={(event) => field.onChange(event.target.value === "" ? undefined : options[Number(event.target.value)].value)}
      onBlur={field.onBlur}
      disabled={props.readOnly}
    >
      <option value="">{isLoading ? "Loading…" : (props.field.placeholder ?? "Select…")}</option>
      {options.map((option, index) => (
        <option key={index} value={index}>
          {optionLabel(option)}
        </option>
      ))}
    </select>
  );
}

export function RadioField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  const { options } = useOptions(props.field, props.schema);
  return (
    <div role="radiogroup" aria-label={props.label} aria-invalid={props.invalid} className="flex flex-wrap gap-x-5 gap-y-2 pt-1">
      {options.map((option, index) => (
        <label key={index} className="inline-flex items-center gap-2 text-sm text-slate-800">
          <input
            type="radio"
            name={field.name}
            className="size-4 accent-indigo-600"
            checked={deepEqual(option.value, field.value)}
            onChange={() => field.onChange(option.value)}
            onBlur={field.onBlur}
            disabled={props.readOnly}
          />
          {optionLabel(option)}
        </label>
      ))}
    </div>
  );
}

/** Renders its own label, beside the box. */
export function CheckboxField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  return (
    <label className="inline-flex items-center gap-2 py-2 text-sm font-medium text-slate-800">
      <input
        {...aria(props)}
        type="checkbox"
        className="size-4 rounded accent-indigo-600"
        name={field.name}
        ref={field.ref}
        checked={field.value === true}
        onChange={(event) => field.onChange(event.target.checked)}
        onBlur={field.onBlur}
        disabled={props.readOnly}
      />
      {!props.compact && props.label}
    </label>
  );
}

/**
 * Several choices, as a list of check boxes: the value is the array of the chosen
 * options' values (in option order). Options come from the field, its data
 * source, or the enum of the array's `items`. `props.columns` (1–4) lays the
 * boxes out in columns.
 */
export function MultiSelectField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  const { options } = useOptions(props.field, props.schema.items ?? {});
  const chosen: unknown[] = Array.isArray(field.value) ? field.value : [];
  const columns = Number(props.field.props?.columns ?? (props.compact ? 1 : 2));
  const toggle = (value: unknown, on: boolean) => {
    const next = options
      .map((option) => option.value)
      .filter((item) => (deepEqual(item, value) ? on : chosen.some((current) => deepEqual(current, item))));
    // Values that are no longer options are kept rather than silently dropped.
    const unknown = chosen.filter((current) => !options.some((option) => deepEqual(option.value, current)));
    field.onChange(next.length || unknown.length ? [...next, ...unknown] : undefined);
  };
  return (
    <div
      role="group"
      aria-label={props.label}
      aria-invalid={props.invalid}
      className="grid gap-x-5 gap-y-1.5 pt-1 sm:[grid-template-columns:repeat(var(--fr-check-cols),minmax(0,1fr))]"
      style={{ ["--fr-check-cols" as string]: Math.min(Math.max(columns, 1), 4) }}
    >
      {options.map((option, index) => (
        <label key={index} className="inline-flex items-start gap-2 text-sm text-slate-800">
          <input
            type="checkbox"
            className="mt-0.5 size-4 shrink-0 rounded accent-indigo-600"
            name={field.name}
            ref={index === 0 ? field.ref : undefined}
            checked={chosen.some((current) => deepEqual(current, option.value))}
            onChange={(event) => toggle(option.value, event.target.checked)}
            onBlur={field.onBlur}
            disabled={props.readOnly}
          />
          {optionLabel(option)}
        </label>
      ))}
    </div>
  );
}
