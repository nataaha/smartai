/**
 * `search`: a typeahead. With a `connection` data source it asks
 * `GET /connections/{id}/lookup` as the user types — live from the source, or
 * from what the connection pulled (ClickHouse, or the Typesense index) — and
 * stores the chosen option's value. Any other source is searched in the browser.
 *
 * `dataSource.parentField` narrows the options to children of another field's
 * value (the facilities of the chosen district). A text field's `lookup`
 * validator uses the same endpoint through {@link RemoteCheck}.
 */
import { useId, useState, type KeyboardEvent } from "react";
import { useController, useWatch } from "react-hook-form";
import { ApiError } from "../api";
import { humanize, inputClass, optionLabel, type FieldComponentProps } from "../context";
import { deepEqual } from "../expressions";
import { useLookup } from "../queries";
import type { DataSource, TableColumn, UIField } from "../types";
import { useDebounced } from "./useDebounced";
import { useOptions } from "./useOptions";

type Choice = { value: unknown; label: string; code?: string | null };

const message = (error: unknown) => (error instanceof ApiError || error instanceof Error ? error.message : "Lookup failed");

function connectionSource(field: UIField | TableColumn): DataSource | null {
  return field.dataSource?.type === "connection" ? field.dataSource : null;
}

/** The label of a stored value of a connection-backed field (its value while loading). */
export function LookupLabel({ field, value }: { field: UIField | TableColumn; value: unknown }) {
  const source = connectionSource(field);
  const result = useLookup(source, { ids: value == null ? [] : [String(value)] });
  const match = result.data?.options.find((option) => option.value === String(value));
  return <>{match?.label ?? String(value)}</>;
}

export function SearchField(props: FieldComponentProps) {
  const { field } = useController({ name: props.name });
  const source = connectionSource(props.field);
  const parentField = source?.parentField ?? undefined;
  const parentValue = useWatch({ name: parentField ?? props.name, disabled: !parentField });
  const parent = parentField && parentValue != null && parentValue !== "" ? String(parentValue) : undefined;
  const waiting = Boolean(parentField && !parent);

  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const q = useDebounced(text, 300);
  const value = field.value;

  const search = useLookup(source, { q, parent }, open && !waiting);
  const current = useLookup(source, { ids: value == null || value === "" ? [] : [String(value)] }, !open);
  // A connection is only ever searched; other sources are filtered here.
  const local = useOptions(source ? { ...props.field, dataSource: null, options: [] } : props.field, props.schema);

  const minChars = source?.minChars ?? 2;
  const choices: Choice[] = source
    ? q.trim().length >= minChars
      ? (search.data?.options ?? [])
      : []
    : local.options
        .map((option) => ({ value: option.value, label: optionLabel(option) }))
        .filter((option) => option.label.toLowerCase().includes(text.trim().toLowerCase()));
  const selectedLabel = source
    ? (current.data?.options.find((option) => option.value === String(value))?.label ?? (value == null ? "" : String(value)))
    : (choices.find((option) => deepEqual(option.value, value))?.label ??
      local.options.find((option) => deepEqual(option.value, value))?.label ??
      (value == null ? "" : String(value)));

  const choose = (choice: Choice | undefined) => {
    if (!choice) return;
    field.onChange(choice.value);
    setText("");
    setOpen(false);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setOpen(true);
      setActive((index) => Math.min(index + 1, Math.max(choices.length - 1, 0)));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => Math.max(index - 1, 0));
    } else if (event.key === "Enter" && open) {
      event.preventDefault();
      choose(choices[active]);
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  };

  let status: string | null = null;
  if (source && open) {
    if (q.trim().length < minChars) status = minChars > 0 ? `Type at least ${minChars} characters` : null;
    else if (search.error) status = `Lookup failed: ${message(search.error)}`;
    else if (search.isFetching && !choices.length) status = "Searching…";
    else if (!choices.length) status = "No matches";
  } else if (open && !choices.length) {
    status = "No matches";
  }

  return (
    <div className="relative">
      <div className="flex gap-1">
        <input
          id={props.id}
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-invalid={props.invalid}
          aria-describedby={props.invalid ? `${props.id}-error` : undefined}
          aria-label={props.compact ? props.label : undefined}
          className={inputClass}
          name={field.name}
          ref={field.ref}
          autoComplete="off"
          value={open ? text : selectedLabel}
          placeholder={
            waiting
              ? `Choose ${humanize(parentField ?? "")} first`
              : (props.field.placeholder ?? (source ? "Search…" : "Select…"))
          }
          disabled={props.readOnly || waiting}
          onFocus={() => {
            setText("");
            setActive(0);
            setOpen(true);
          }}
          onChange={(event) => {
            setText(event.target.value);
            setActive(0);
            setOpen(true);
          }}
          onBlur={() => {
            setOpen(false);
            field.onBlur();
          }}
          onKeyDown={onKeyDown}
        />
        {value != null && value !== "" && !props.readOnly && (
          <button
            type="button"
            aria-label={`Clear ${props.label}`}
            className="px-2 text-slate-400 hover:text-slate-700"
            onClick={() => field.onChange(undefined)}
          >
            ×
          </button>
        )}
      </div>
      {open && (
        <ul
          id={listId}
          role="listbox"
          className="absolute z-20 mt-1 max-h-60 w-full overflow-auto rounded-md border border-slate-200 bg-white py-1 text-sm shadow-lg"
        >
          {status && <li className="px-3 py-2 text-xs text-slate-500">{status}</li>}
          {choices.map((choice, index) => (
            <li
              key={`${String(choice.value)}-${index}`}
              role="option"
              aria-selected={deepEqual(choice.value, value)}
              className={`flex cursor-pointer justify-between gap-3 px-3 py-2 ${
                index === active ? "bg-indigo-50 text-indigo-900" : "text-slate-800"
              }`}
              // Keep the focus in the input, so blur does not close the list first.
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => setActive(index)}
              onClick={() => choose(choice)}
            >
              <span>{choice.label}</span>
              {choice.code && <span className="font-mono text-xs text-slate-400">{choice.code}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Under a text field with a `lookup` validator: whether the connection knows the value. */
export function RemoteCheck({ source, value }: { source: DataSource; value: unknown }) {
  const wanted = useDebounced(value == null ? "" : String(value).trim(), 500);
  const result = useLookup(source, { ids: wanted ? [wanted] : [] }, Boolean(wanted));
  if (!wanted) return null;
  if (result.error) {
    return <p className="mt-1 text-xs text-amber-700">Could not check this value: {message(result.error)}</p>;
  }
  if (!result.data || result.isPlaceholderData) return <p className="mt-1 text-xs text-slate-500">Checking…</p>;
  const match = result.data.options.find((option) => option.value === wanted);
  return match ? (
    <p className="mt-1 text-xs text-emerald-700">✓ {match.label}</p>
  ) : (
    <p className="mt-1 text-xs text-red-600" role="alert">
      {source.message ?? "This value was not found."}
    </p>
  );
}
