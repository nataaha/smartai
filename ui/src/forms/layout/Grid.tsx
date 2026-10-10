import type { CSSProperties } from "react";
import { get, useFormContext, useFormState, useWatch } from "react-hook-form";
import { labelOf, schemaAt, useFormRuntime } from "../context";
import { DisplayValue } from "../fields/DisplayValue";
import { selfLabelled } from "../registry";
import type { ColSpan } from "../types";

function spanStyle(colSpan: ColSpan | undefined, columns: number): CSSProperties {
  const spans = typeof colSpan === "number" ? { xs: colSpan } : (colSpan ?? {});
  const style: Record<string, number> = {};
  for (const [breakpoint, span] of Object.entries(spans)) {
    if (typeof span === "number") style[`--fr-${breakpoint}`] = Math.min(span, columns);
  }
  return style as CSSProperties;
}

function Suggestion({ name, value }: { name: string; value: unknown }) {
  const { setValue } = useFormContext();
  return (
    <p className="text-xs text-slate-600">
      Suggested: <span className="font-medium">{String(value)}</span>{" "}
      <button
        type="button"
        className="font-medium text-indigo-700 underline"
        onClick={() => setValue(name, value, { shouldDirty: true, shouldValidate: true })}
      >
        Use
      </button>
    </p>
  );
}

/** One field of the form: label, control from the registry, help text, error. */
export function FieldRenderer({ name, display = false }: { name: string; display?: boolean }) {
  const { definition, fields, hidden, components, readOnly, suggestions } = useFormRuntime();
  const { errors } = useFormState({ name });
  const value = useWatch({ name, disabled: !(display || readOnly) });
  const field = fields.get(name);
  if (!field || hidden.has(name)) return null;

  const schema = schemaAt(definition.schema, name);
  const label = labelOf(field, schema);
  const id = `field-${name.replace(/\./g, "-")}`;
  const columns = definition.ui.layout.columns;
  const component = field.component ?? "text";
  const Component = components[component] ?? components.text;
  const calculated = field.behavior?.mode === "calculated";
  const required = !readOnly && !calculated && (definition.schema.required ?? []).includes(name);
  const error = get(errors, name);
  const message = (error?.message ?? error?.root?.message) as string | undefined;

  if (display || readOnly) {
    return (
      <div className="fr-col" style={spanStyle(field.colSpan, columns)}>
        <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</dt>
        <dd className="mt-1 text-sm text-slate-900">
          <DisplayValue field={field} schema={schema} value={value} />
        </dd>
      </div>
    );
  }

  return (
    <div className="fr-col space-y-1" style={spanStyle(field.colSpan, columns)} data-field={name}>
      {!selfLabelled.has(component) && (
        <label htmlFor={id} className="block text-sm font-medium text-slate-800">
          {label}
          {required && <span className="text-red-600" aria-hidden> *</span>}
          {calculated && <span className="ml-2 text-xs font-normal text-slate-500">calculated</span>}
        </label>
      )}
      <Component
        field={field}
        name={name}
        schema={schema}
        id={id}
        label={label}
        readOnly={field.readOnly === true || calculated}
        invalid={Boolean(message)}
      />
      {field.description && <p className="text-xs text-slate-500">{field.description}</p>}
      {name in suggestions && <Suggestion name={name} value={suggestions[name]} />}
      {message && (
        <p id={`${id}-error`} role="alert" className="text-sm text-red-600">
          {message}
        </p>
      )}
    </div>
  );
}

/** Fields laid out on the form's responsive grid. */
export function Grid({ names, display = false }: { names: string[]; display?: boolean }) {
  const { definition, readOnly } = useFormRuntime();
  const { columns, gap } = definition.ui.layout;
  const style = { "--fr-cols": columns, "--fr-gap": gap } as CSSProperties;
  const Wrapper = display || readOnly ? "dl" : "div";
  return (
    <Wrapper className="fr-grid" style={style}>
      {names.map((name) => (
        <FieldRenderer key={name} name={name} display={display} />
      ))}
    </Wrapper>
  );
}
