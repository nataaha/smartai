import { zodResolver } from "@hookform/resolvers/zod";
import { useMemo, useState } from "react";
import { FormProvider, get, useFieldArray, useForm, useFormState, type Resolver } from "react-hook-form";
import {
  buttonClass,
  columnComponent,
  humanize,
  primaryButtonClass,
  schemaAt,
  useFormRuntime,
  type FieldComponentProps,
} from "../context";
import { Modal } from "../layout/Modal";
import { clean } from "../rules";
import type { FormValues, JsonSchema, TableColumn, UIField } from "../types";
import { zodFromJsonSchema } from "../zodFromJsonSchema";
import { DisplayValue } from "./DisplayValue";

const columnLabel = (column: TableColumn, items: JsonSchema) => column.label || schemaAt(items, column.name).title || humanize(column.name);

/**
 * An array of objects edited as rows (React Hook Form's `useFieldArray`).
 * `props`: `addable`, `deletable`, `editable` (all default true), and `editMode`:
 * `inline` (default) edits every cell in place; `dialog` lists the rows read-only
 * with Edit / Delete, and adds or edits one row at a time in a pop-up
 * (`itemLabel` names a row there: "Add allergy").
 * Columns come from `columns`, or from the properties of the row schema.
 */
export function TableField(props: FieldComponentProps) {
  const { field, schema } = props;
  const definition = field as UIField;
  const items = schema.items ?? definition.array?.itemSchema ?? {};
  const columns: TableColumn[] =
    definition.columns ?? Object.keys(items.properties ?? {}).map((column) => ({ name: column }));
  return definition.props?.editMode === "dialog" ? (
    <DialogTable {...props} items={items} columns={columns} />
  ) : (
    <InlineTable {...props} items={items} columns={columns} />
  );
}

type TableProps = FieldComponentProps & { items: JsonSchema; columns: TableColumn[] };

function flags({ field, readOnly, schema }: FieldComponentProps, rows: number) {
  const props = (field as UIField).props ?? {};
  return {
    canAdd: !readOnly && props.addable !== false && rows < (schema.maxItems ?? Infinity),
    canDelete: !readOnly && props.deletable !== false,
    editable: !readOnly && props.editable !== false,
  };
}

function InlineTable(props: TableProps) {
  const { name, id, label, items, columns } = props;
  const { components } = useFormRuntime();
  const { fields: rows, append, remove } = useFieldArray({ name });
  const { errors } = useFormState({ name });
  const required = new Set(items.required ?? []);
  const { canAdd, canDelete, editable } = flags(props, rows.length);

  return (
    <div className="space-y-2">
      <div className="overflow-x-auto rounded-md border border-slate-200">
        <table id={id} aria-label={label} className="min-w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
            <tr>
              {columns.map((column) => (
                <th key={column.name} scope="col" className="px-3 py-2 font-medium">
                  {columnLabel(column, items)}
                  {required.has(column.name) && <span className="text-red-600"> *</span>}
                </th>
              ))}
              {canDelete && <th scope="col" className="w-0 px-3 py-2" />}
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={columns.length + 1} className="px-3 py-4 text-center text-slate-400">
                  No rows yet
                </td>
              </tr>
            )}
            {rows.map((row, index) => (
              <tr key={row.id} className="border-t border-slate-100 align-top">
                {columns.map((column) => {
                  const cell = `${name}.${index}.${column.name}`;
                  const cellSchema = schemaAt(items, column.name);
                  const cellLabel = `${columnLabel(column, items)} ${index + 1}`;
                  const Component = components[columnComponent(column, cellSchema)] ?? components.text;
                  const message = get(errors, cell)?.message as string | undefined;
                  return (
                    <td key={column.name} className="min-w-36 px-2 py-2">
                      <Component
                        field={column}
                        name={cell}
                        schema={cellSchema}
                        id={`${id}-${index}-${column.name}`}
                        label={cellLabel}
                        readOnly={!editable || column.readOnly === true}
                        invalid={Boolean(message)}
                        compact
                      />
                      {message && (
                        <p id={`${id}-${index}-${column.name}-error`} role="alert" className="mt-1 text-xs text-red-600">
                          {message}
                        </p>
                      )}
                    </td>
                  );
                })}
                {canDelete && (
                  <td className="px-2 py-2">
                    <button type="button" className={buttonClass} aria-label={`Remove row ${index + 1}`} onClick={() => remove(index)}>
                      Remove
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canAdd && (
        <button type="button" className={buttonClass} onClick={() => append({})}>
          Add row
        </button>
      )}
    </div>
  );
}

function DialogTable(props: TableProps) {
  const { name, id, label, items, columns } = props;
  const { fields: rows, append, remove, update } = useFieldArray({ name });
  const { errors } = useFormState({ name });
  const { canAdd, canDelete, editable } = flags(props, rows.length);
  // `null`: closed; -1: a new row; otherwise the index of the row being edited.
  const [editing, setEditing] = useState<number | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);
  const itemProp = (props.field as UIField).props?.itemLabel;
  const itemName = typeof itemProp === "string" && itemProp ? itemProp : "row";

  function save(row: FormValues) {
    if (editing === -1) append(row);
    else if (editing !== null) update(editing, row);
    setEditing(null);
  }

  return (
    <div className="space-y-2">
      <div className="overflow-x-auto rounded-md border border-slate-200">
        <table id={id} aria-label={label} className="min-w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
            <tr>
              {columns.map((column) => (
                <th key={column.name} scope="col" className="px-3 py-2 font-medium">
                  {columnLabel(column, items)}
                </th>
              ))}
              {(editable || canDelete) && <th scope="col" className="w-0 px-3 py-2" />}
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={columns.length + 1} className="px-3 py-4 text-center text-slate-400">
                  No rows yet
                </td>
              </tr>
            )}
            {rows.map((row, index) => {
              const values = row as unknown as FormValues;
              const invalid = Boolean(get(errors, `${name}.${index}`));
              return (
                <tr key={row.id} className="border-t border-slate-100 align-top" data-invalid={invalid || undefined}>
                  {columns.map((column) => (
                    <td key={column.name} className="px-3 py-2">
                      <DisplayValue field={column} schema={schemaAt(items, column.name)} value={values[column.name]} />
                    </td>
                  ))}
                  {(editable || canDelete) && (
                    <td className="whitespace-nowrap px-2 py-1.5 text-right">
                      {invalid && (
                        <span role="alert" className="mr-2 text-xs text-red-600">
                          Fix this row
                        </span>
                      )}
                      {confirming === index ? (
                        <span className="inline-flex items-center gap-1.5 text-xs text-slate-600">
                          Delete?
                          <button
                            type="button"
                            className="rounded px-2 py-1 font-medium text-red-600 hover:bg-red-50"
                            onClick={() => {
                              remove(index);
                              setConfirming(null);
                            }}
                          >
                            Yes, delete
                          </button>
                          <button type="button" className="rounded px-2 py-1 hover:bg-slate-100" onClick={() => setConfirming(null)}>
                            No
                          </button>
                        </span>
                      ) : (
                        <span className="inline-flex gap-1">
                          {editable && (
                            <button type="button" className="rounded px-2 py-1 text-sm font-medium text-indigo-600 hover:bg-indigo-50" aria-label={`Edit row ${index + 1}`} onClick={() => setEditing(index)}>
                              Edit
                            </button>
                          )}
                          {canDelete && (
                            <button type="button" className="rounded px-2 py-1 text-sm font-medium text-slate-500 hover:bg-red-50 hover:text-red-600" aria-label={`Delete row ${index + 1}`} onClick={() => setConfirming(index)}>
                              Delete
                            </button>
                          )}
                        </span>
                      )}
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {canAdd && (
        <button type="button" className={buttonClass} onClick={() => setEditing(-1)}>
          Add row
        </button>
      )}
      {editing !== null && (
        <RowDialog
          title={editing === -1 ? `Add ${itemName}` : `Edit ${itemName} ${editing + 1}`}
          items={items}
          columns={columns}
          initial={editing === -1 ? {} : stripId(rows[editing] as unknown as FormValues)}
          onSave={save}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}

/** `useFieldArray` adds its own `id` key to each row; it is not part of the data. */
function stripId({ id: _id, ...row }: FormValues): FormValues {
  return row;
}

/** One row, in a pop-up with its own form: full-size controls, labels and validation. */
function RowDialog({
  title,
  items,
  columns,
  initial,
  onSave,
  onClose,
}: {
  title: string;
  items: JsonSchema;
  columns: TableColumn[];
  initial: FormValues;
  onSave: (row: FormValues) => void;
  onClose: () => void;
}) {
  const { components } = useFormRuntime();
  const resolver = useMemo<Resolver<FormValues>>(() => {
    const validate = zodResolver(zodFromJsonSchema(items));
    return (values, context, options) => validate(clean(values), context, options as never) as ReturnType<Resolver<FormValues>>;
  }, [items]);
  const methods = useForm<FormValues>({ defaultValues: initial, resolver, mode: "onTouched" });
  const { errors } = methods.formState;
  const required = new Set(items.required ?? []);
  const submit = methods.handleSubmit((row) => onSave(row));

  return (
    <Modal title={title} onClose={onClose}>
      <FormProvider {...methods}>
        <div className="space-y-4">
          {columns.map((column) => {
            const cellSchema = schemaAt(items, column.name);
            const component = columnComponent(column, cellSchema);
            const Component = components[component] ?? components.text;
            const fieldId = `row-${column.name}`;
            const message = get(errors, column.name)?.message as string | undefined;
            const text = columnLabel(column, items);
            return (
              <div key={column.name} className="space-y-1">
                {component !== "checkbox" && (
                  <label htmlFor={fieldId} className="block text-sm font-medium text-slate-800">
                    {text}
                    {required.has(column.name) && <span className="text-red-600" aria-hidden> *</span>}
                  </label>
                )}
                <Component field={column} name={column.name} schema={cellSchema} id={fieldId} label={text} readOnly={column.readOnly === true} invalid={Boolean(message)} />
                {message && (
                  <p id={`${fieldId}-error`} role="alert" className="text-sm text-red-600">
                    {message}
                  </p>
                )}
              </div>
            );
          })}
        </div>
        <div className="mt-6 flex justify-end gap-3 border-t border-slate-200 pt-4">
          <button type="button" className={buttonClass} onClick={onClose}>
            Cancel
          </button>
          <button type="button" className={primaryButtonClass} onClick={() => void submit()}>
            Save row
          </button>
        </div>
      </FormProvider>
    </Modal>
  );
}
