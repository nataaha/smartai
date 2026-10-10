/** Form building blocks shared by the HTTP and DHIS2 connection editors. */
import type { ReactNode } from "react";
import type { FieldError, UseFormRegister } from "react-hook-form";
import { inputClass } from "../../forms/context";
import { Card } from "../workspace/ui";

/** Any react-hook-form form — only its errors are read. */
export type AnyForm = { formState: { errors: object } };

/** Dotted path into the form errors. */
export function errorAt(form: AnyForm, path: string): string | undefined {
  let current: unknown = form.formState.errors;
  for (const part of path.split(".")) current = (current as Record<string, unknown> | undefined)?.[part];
  return (current as FieldError | undefined)?.message;
}

export function Field({ form, name, label, hint, children }: { form: AnyForm; name: string; label: string; hint?: ReactNode; children: ReactNode }) {
  const error = errorAt(form, name);
  // Error and hint stay outside the label, so the input's accessible name is just `label`.
  return (
    <div>
      <label className="block">
        <span className="mb-1 block text-sm font-medium text-slate-700">{label}</span>
        {children}
      </label>
      {error ? (
        <span className="mt-1 block text-xs text-red-600" role="alert">
          {error}
        </span>
      ) : (
        hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>
      )}
    </div>
  );
}

export function Section({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <Card className="p-5">
      <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
      {description && <p className="mt-0.5 text-xs text-slate-500">{description}</p>}
      <div className="mt-4 grid gap-4 sm:grid-cols-2">{children}</div>
    </Card>
  );
}

export const wide = "sm:col-span-2";

/** What a connection is for, and whether its metadata is indexed for search fields. */
export function UsageFields({
  form,
  register,
  indexable,
}: {
  form: AnyForm;
  // Both editors' forms have `usage` and `search_index`.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  register: UseFormRegister<any>;
  indexable: boolean;
}) {
  return (
    <>
      <Field
        form={form}
        name="usage"
        label="Used for"
        hint="Forms: search fields and validators query it. Forms only is never pulled on a schedule."
      >
        <select className={inputClass} {...register("usage")}>
          <option value="pull">Pulling data into ClickHouse</option>
          <option value="forms">Form lookups only</option>
          <option value="both">Both</option>
        </select>
      </Field>
      <div>
        <label className={`flex items-center gap-2 pt-7 text-sm ${indexable ? "text-slate-700" : "text-slate-400"}`}>
          <input type="checkbox" disabled={!indexable} {...register("search_index")} /> Index its metadata for fast search
          (Typesense)
        </label>
        {errorAt(form, "search_index") && (
          <span className="mt-1 block text-xs text-red-600" role="alert">
            {errorAt(form, "search_index")}
          </span>
        )}
      </div>
    </>
  );
}
