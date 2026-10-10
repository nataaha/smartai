/** Settings of the selected field: label, type, validation, options, width, visibility. */
import { useEffect, useState, type ReactNode } from "react";
import {
  useFormConnections,
  useFormDefinition,
  useForms,
  type DataSource,
  type FormDefinition,
  type LookupMode,
  type Option,
} from "../../forms";
import { inputClass } from "../../forms/context";
import {
  changeColumnKind,
  changeKind,
  COLUMN_KINDS,
  FIELD_KINDS,
  fieldName,
  fieldOrder,
  fromExpression,
  getColumns,
  getField,
  labelOf,
  newColumn,
  setColumns,
  moveToSection,
  patchField,
  removeField,
  renameField,
  setOptions,
  slug,
  toExpression,
  widthOf,
  WIDTHS,
  type ColumnKind,
  type ColumnView,
  type FieldKind,
  type SimpleCondition,
} from "./model";

export function Setting({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block text-sm">
      <span className="font-medium text-slate-700">{label}</span>
      <div className="mt-1">{children}</div>
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </label>
  );
}

/** Like `Setting`, for a group of controls (a label cannot hold other labels). */
function SettingGroup({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div className="block text-sm" role="group" aria-label={label}>
      <span className="font-medium text-slate-700">{label}</span>
      <div className="mt-1">{children}</div>
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </div>
  );
}

const small = `${inputClass} py-1.5`;
const num = (text: string) => (text.trim() === "" || Number.isNaN(Number(text)) ? undefined : Number(text));

function OptionsEditor({ options, onChange }: { options: Option[]; onChange: (options: Option[]) => void }) {
  // The stored value follows the label only while it was derived from it, so
  // relabelling an established option never orphans answers already captured.
  const derived = (option: Option) => option.value === slug(option.label ?? "") || /^option-\d+$/.test(String(option.value));
  const update = (index: number, label: string) =>
    onChange(options.map((option, i) => (i === index ? { value: derived(option) ? slug(label) || option.value : option.value, label } : option)));
  return (
    <div className="space-y-1.5">
      {options.map((option, index) => (
        <div key={index} className="flex items-center gap-1.5">
          <input aria-label={`Option ${index + 1}`} className={small} value={option.label ?? String(option.value ?? "")} onChange={(e) => update(index, e.target.value)} />
          <button
            type="button"
            aria-label={`Remove option ${index + 1}`}
            className="rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-red-600"
            onClick={() => onChange(options.filter((_, i) => i !== index))}
          >
            ×
          </button>
        </div>
      ))}
      <button
        type="button"
        className="text-sm font-medium text-indigo-600 hover:text-indigo-500"
        onClick={() => onChange([...options, { value: `option-${options.length + 1}`, label: `Option ${options.length + 1}` }])}
      >
        + Add option
      </button>
    </div>
  );
}

const MODE_LABELS: Record<LookupMode, string> = {
  live: "Live, from the source",
  cache: "Stored copy (ClickHouse)",
  index: "Search index (Typesense)",
};

/**
 * Where a search field (or a text field's validator) looks values up: a
 * connection enabled for forms, what in it, and how.
 */
export function ConnectionSourceSettings({
  source,
  fields,
  validator = false,
  onChange,
}: {
  source: DataSource | null | undefined;
  /** Other fields of the form, for "filter by". */
  fields: { name: string; label: string }[];
  validator?: boolean;
  onChange: (source: DataSource | undefined) => void;
}) {
  const connections = useFormConnections();
  const current = source?.type === "connection" ? source : null;
  const connection = connections.data?.find((item) => item.id === current?.connection);
  const update = (patch: Partial<DataSource>) => {
    const next: DataSource = { ...(current ?? { type: "connection" }), ...patch };
    for (const key of Object.keys(next) as (keyof DataSource)[]) {
      if (next[key] === undefined || next[key] === "") delete next[key];
    }
    onChange(next);
  };

  if (connections.isLoading) return <p className="text-xs text-slate-500">Loading connections…</p>;
  if (!connections.data?.length) {
    return (
      <p className="text-xs text-slate-500">
        No connection is enabled for forms yet. Set a connection's “Used for” to forms or both.
      </p>
    );
  }
  return (
    <div className="space-y-2">
      <select
        aria-label={validator ? "Validate against" : "Connection"}
        className={small}
        value={current?.connection ?? ""}
        onChange={(e) => {
          const picked = connections.data?.find((item) => item.id === e.target.value);
          if (!picked) return onChange(undefined);
          onChange({
            type: "connection",
            connection: picked.id,
            resource: picked.resources[0],
            mode: picked.modes.includes("cache") ? "cache" : picked.modes[0],
          });
        }}
      >
        <option value="">{validator ? "No check" : "Choose a connection"}</option>
        {connections.data.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name}
          </option>
        ))}
      </select>
      {current && connection && (
        <>
          <div className="grid grid-cols-2 gap-2">
            <Setting label="Look up">
              <select className={small} value={current.resource ?? ""} onChange={(e) => update({ resource: e.target.value })}>
                {connection.resources.map((resource) => (
                  <option key={resource} value={resource}>
                    {resource}
                  </option>
                ))}
              </select>
            </Setting>
            <Setting label="From">
              <select
                className={small}
                value={current.mode ?? "cache"}
                onChange={(e) => update({ mode: e.target.value as LookupMode })}
              >
                {connection.modes.map((mode) => (
                  <option key={mode} value={mode}>
                    {MODE_LABELS[mode]}
                  </option>
                ))}
              </select>
            </Setting>
          </div>
          {validator ? (
            <Setting label="Message when not found">
              <input
                className={small}
                value={current.message ?? ""}
                placeholder="This value was not found."
                onChange={(e) => update({ message: e.target.value || undefined })}
              />
            </Setting>
          ) : (
            <div className="grid grid-cols-2 gap-2">
              <Setting label="Filter by" hint="Options under this field's value.">
                <select className={small} value={current.parentField ?? ""} onChange={(e) => update({ parentField: e.target.value || undefined })}>
                  <option value="">Nothing</option>
                  {fields.map((field) => (
                    <option key={field.name} value={field.name}>
                      {field.label}
                    </option>
                  ))}
                </select>
              </Setting>
              <Setting label="Search after">
                <input
                  type="number"
                  min={0}
                  max={20}
                  className={small}
                  value={current.minChars ?? 2}
                  onChange={(e) => update({ minChars: num(e.target.value) })}
                />
              </Setting>
            </div>
          )}
        </>
      )}
      {current && !connection && (
        <p className="text-xs text-amber-700">This connection is no longer enabled for forms, or you cannot see it.</p>
      )}
    </div>
  );
}

/** The form a link points at, and which of its fields name a record in the picker. */
export function ReferenceSettings({
  props,
  selfId,
  onChange,
}: {
  props: Record<string, unknown> | undefined;
  selfId: string;
  onChange: (props: Record<string, unknown>) => void;
}) {
  const forms = useForms();
  const form = typeof props?.form === "string" ? props.form : "";
  const labelFields = Array.isArray(props?.labelFields) ? (props.labelFields as string[]) : [];
  const latest = forms.data?.find((item) => item.id === form)?.version;
  const target = useFormDefinition(form || undefined, latest, { enabled: Boolean(latest) });
  const candidates = (target.data?.ui.fields ?? []).filter((field) => field.component !== "table" && field.component !== "image");
  return (
    <div className="space-y-2">
      <select aria-label="Linked form" className={small} value={form} onChange={(e) => onChange({ ...props, form: e.target.value, labelFields: [] })}>
        <option value="">Choose a form…</option>
        {(forms.data ?? [])
          .filter((item) => item.id !== selfId)
          .map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
      </select>
      <p className="text-xs text-slate-500">Lists that form's records that belong to the same parent record — e.g. this patient's lab requests.</p>
      {candidates.length > 0 && (
        <fieldset>
          <legend className="text-xs font-medium text-slate-600">Show records as</legend>
          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
            {candidates.map((field) => (
              <label key={field.name} className="flex items-center gap-1.5 text-xs text-slate-700">
                <input
                  type="checkbox"
                  className="size-3.5 rounded border-slate-300 text-indigo-600"
                  checked={labelFields.includes(field.name)}
                  onChange={(e) =>
                    onChange({ ...props, form, labelFields: e.target.checked ? [...labelFields, field.name] : labelFields.filter((name) => name !== field.name) })
                  }
                />
                {field.label ?? target.data?.data.schema.properties?.[field.name]?.title ?? field.name}
              </label>
            ))}
          </div>
        </fieldset>
      )}
    </div>
  );
}

const autoKey = (key: string, title: string | undefined) => /^column\d+$/.test(key) || key === fieldName(title ?? "", []);

/** Table columns: the properties of the row schema, with their type, options and whether a row needs them. */
function ColumnsEditor({ spec, name, onChange }: { spec: FormDefinition; name: string; onChange: (spec: FormDefinition) => void }) {
  const columns = getColumns(spec, name);
  const [open, setOpen] = useState<string | null>(null);
  const write = (next: ColumnView[]) => onChange(setColumns(spec, name, next));
  const change = (index: number, column: ColumnView) => write(columns.map((item, i) => (i === index ? column : item)));
  return (
    <div className="space-y-1.5">
      {columns.map((column, index) => {
        const expandable = column.kind === "select" || column.kind === "reference";
        return (
          <div key={column.key} className="rounded-md border border-slate-200 p-1.5">
            <div className="flex items-center gap-1.5">
              <input
                aria-label={`Column ${index + 1} label`}
                className={small}
                value={column.schema.title ?? column.key}
                onChange={(e) => {
                  const title = e.target.value;
                  // The key follows the label while it was derived from it, like option values.
                  const others = columns.filter((_, i) => i !== index).map((item) => item.key);
                  const key = autoKey(column.key, column.schema.title) && title.trim() ? fieldName(title, others) : column.key;
                  change(index, { ...column, key, ui: { ...column.ui, name: key }, schema: { ...column.schema, title } });
                }}
              />
              <select
                aria-label={`Column ${index + 1} type`}
                className="rounded-md border border-slate-300 bg-white px-1.5 py-1.5 text-sm"
                value={column.kind}
                onChange={(e) => {
                  const kind = e.target.value as ColumnKind;
                  change(index, changeColumnKind(column, kind));
                  if (kind === "select" || kind === "reference") setOpen(column.key);
                }}
              >
                {Object.entries(COLUMN_KINDS).map(([id, type]) => (
                  <option key={id} value={id}>
                    {type.label}
                  </option>
                ))}
              </select>
              <label className="flex items-center gap-1 text-xs text-slate-600" title="Every row needs a value">
                <input type="checkbox" aria-label={`Column ${index + 1} required`} checked={column.required} onChange={(e) => change(index, { ...column, required: e.target.checked })} />
                Req.
              </label>
              <button type="button" aria-label={`Remove column ${index + 1}`} className="rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-red-600" onClick={() => write(columns.filter((_, i) => i !== index))}>
                ×
              </button>
            </div>
            {expandable && (
              <div className="mt-1.5 pl-1">
                {open === column.key ? (
                  column.kind === "select" ? (
                    <OptionsEditor
                      options={column.ui.options ?? []}
                      onChange={(options) =>
                        change(index, { ...column, ui: { ...column.ui, options }, schema: { ...column.schema, enum: options.map((option) => option.value) } })
                      }
                    />
                  ) : (
                    <ReferenceSettings props={column.ui.props} selfId={spec.id} onChange={(props) => change(index, { ...column, ui: { ...column.ui, props } })} />
                  )
                ) : (
                  <button type="button" className="text-xs font-medium text-indigo-600 hover:text-indigo-500" onClick={() => setOpen(column.key)}>
                    {column.kind === "select" ? `Options (${column.ui.options?.length ?? 0})` : "Linked form…"}
                  </button>
                )}
              </div>
            )}
          </div>
        );
      })}
      <button
        type="button"
        className="text-sm font-medium text-indigo-600 hover:text-indigo-500"
        onClick={() => write([...columns, newColumn(columns.map((column) => column.key))])}
      >
        + Add column
      </button>
    </div>
  );
}

/** How rows are added and changed: in place, or one at a time in a pop-up. */
function TableSettings({ spec, name, onChange }: { spec: FormDefinition; name: string; onChange: (spec: FormDefinition) => void }) {
  const props = getField(spec, name)?.ui.props ?? {};
  const set = (patch: Record<string, unknown>) => onChange(patchField(spec, name, { ui: { props: { ...props, ...patch } } }));
  const dialog = props.editMode === "dialog";
  return (
    <div className="space-y-2">
      <div className="inline-flex overflow-hidden rounded-md border border-slate-300" role="group" aria-label="Row editing">
        {(
          [
            ["inline", "In the table"],
            ["dialog", "In a pop-up"],
          ] as const
        ).map(([mode, label]) => (
          <button
            key={mode}
            type="button"
            aria-pressed={(mode === "dialog") === dialog}
            onClick={() => set({ editMode: mode === "dialog" ? "dialog" : undefined })}
            className={`px-3 py-1 text-sm ${(mode === "dialog") === dialog ? "bg-indigo-600 text-white" : "bg-white text-slate-700 hover:bg-slate-50"}`}
          >
            {label}
          </button>
        ))}
      </div>
      {dialog && (
        <input
          aria-label="Name of one row"
          className={small}
          placeholder="Name of one row, e.g. allergy"
          value={typeof props.itemLabel === "string" ? props.itemLabel : ""}
          onChange={(e) => set({ itemLabel: e.target.value || undefined })}
        />
      )}
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {(
          [
            ["addable", "Add rows"],
            ["editable", "Edit rows"],
            ["deletable", "Delete rows"],
          ] as const
        ).map(([flag, label]) => (
          <label key={flag} className="flex items-center gap-1.5 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded border-slate-300 text-indigo-600" checked={props[flag] !== false} onChange={(e) => set({ [flag]: e.target.checked ? undefined : false })} />
            {label}
          </label>
        ))}
      </div>
    </div>
  );
}

function VisibilityEditor({ spec, name, onChange }: { spec: FormDefinition; name: string; onChange: (spec: FormDefinition) => void }) {
  const field = getField(spec, name)!;
  const condition = fromExpression(field.ui.visibleWhen);
  if (condition === "custom") {
    return <p className="text-xs text-slate-500">This field has a custom condition. Edit it in the JSON tab.</p>;
  }
  const others = fieldOrder(spec).filter((other) => other !== name);
  const set = (next: SimpleCondition | null) => onChange(patchField(spec, name, { ui: { visibleWhen: toExpression(next) } }));
  if (!condition) {
    return (
      <button type="button" className="text-sm font-medium text-indigo-600 hover:text-indigo-500" disabled={!others.length} onClick={() => set({ field: others[0], op: "filled" })}>
        + Show only when…
      </button>
    );
  }
  const target = getField(spec, condition.field);
  const choices = target?.ui.options ?? [];
  return (
    <div className="space-y-1.5 rounded-md border border-slate-200 bg-slate-50 p-2">
      <div className="flex flex-wrap items-center gap-1.5 text-sm">
        <span className="text-slate-600">Show when</span>
        <select aria-label="Condition field" className="rounded-md border border-slate-300 bg-white px-1.5 py-1 text-sm" value={condition.field} onChange={(e) => set({ ...condition, field: e.target.value, value: undefined })}>
          {others.map((other) => (
            <option key={other} value={other}>
              {labelOf(spec, other)}
            </option>
          ))}
        </select>
        <select aria-label="Condition" className="rounded-md border border-slate-300 bg-white px-1.5 py-1 text-sm" value={condition.op} onChange={(e) => set({ ...condition, op: e.target.value as SimpleCondition["op"] })}>
          <option value="filled">is filled in</option>
          <option value="empty">is empty</option>
          <option value="eq">is</option>
          <option value="ne">is not</option>
        </select>
        {(condition.op === "eq" || condition.op === "ne") &&
          (target?.kind === "checkbox" ? (
            <select aria-label="Condition value" className="rounded-md border border-slate-300 bg-white px-1.5 py-1 text-sm" value={String(condition.value ?? true)} onChange={(e) => set({ ...condition, value: e.target.value === "true" })}>
              <option value="true">checked</option>
              <option value="false">not checked</option>
            </select>
          ) : choices.length ? (
            <select aria-label="Condition value" className="rounded-md border border-slate-300 bg-white px-1.5 py-1 text-sm" value={String(condition.value ?? "")} onChange={(e) => set({ ...condition, value: e.target.value })}>
              <option value="">—</option>
              {choices.map((choice) => (
                <option key={String(choice.value)} value={String(choice.value)}>
                  {choice.label ?? String(choice.value)}
                </option>
              ))}
            </select>
          ) : (
            <input
              aria-label="Condition value"
              className="w-28 rounded-md border border-slate-300 bg-white px-1.5 py-1 text-sm"
              value={String(condition.value ?? "")}
              onChange={(e) => set({ ...condition, value: target?.kind === "number" || target?.kind === "integer" ? num(e.target.value) : e.target.value })}
            />
          ))}
      </div>
      <button type="button" className="text-xs font-medium text-slate-500 hover:text-red-600" onClick={() => set(null)}>
        Always show
      </button>
    </div>
  );
}

/** The key under which the value is stored; committed on blur, since renaming rewrites references. */
function NameInput({ spec, name, onChange }: { spec: FormDefinition; name: string; onChange: (spec: FormDefinition, name: string) => void }) {
  const [draft, setDraft] = useState(name);
  useEffect(() => setDraft(name), [name]);
  const valid = /^[A-Za-z_][A-Za-z0-9_]*$/.test(draft);
  const taken = draft !== name && Boolean(spec.data.schema.properties?.[draft]);
  return (
    <Setting label="Data key" hint={taken ? <span className="text-red-600">Another field uses this key.</span> : !valid ? <span className="text-red-600">Letters, digits and _ only.</span> : "Where the answer is stored and exported. Changing it affects reports."}>
      <input
        className={`${small} font-mono`}
        value={draft}
        aria-invalid={!valid || taken}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          if (valid && !taken && draft !== name) onChange(renameField(spec, name, draft), draft);
          else setDraft(name);
        }}
      />
    </Setting>
  );
}

export function FieldEditor({
  spec,
  name,
  onChange,
  onSelect,
}: {
  spec: FormDefinition;
  name: string;
  onChange: (spec: FormDefinition) => void;
  onSelect: (name: string | null) => void;
}) {
  const field = getField(spec, name);
  if (!field) return null;
  const { ui, prop, required, kind } = field;
  const set = (patch: Parameters<typeof patchField>[2]) => onChange(patchField(spec, name, patch));
  const sectioned = spec.ui.layout.type !== "grid" && spec.ui.steps.length > 0;
  const section = spec.ui.steps.find((step) => step.fields.includes(name));
  const textual = kind === "text" || kind === "textarea";
  const numeric = kind === "number" || kind === "integer";

  return (
    <div className="space-y-4">
      <Setting label="Question">
        <input className={small} value={ui.label ?? prop.title ?? ""} onChange={(e) => set({ ui: { label: e.target.value }, prop: { title: e.target.value } })} />
      </Setting>
      <Setting label="Type">
        <select
          className={small}
          value={kind}
          onChange={(e) => onChange(changeKind(spec, name, e.target.value as Exclude<FieldKind, "custom">))}
        >
          {kind === "custom" && <option value="custom">Custom ({ui.component})</option>}
          {Object.entries(FIELD_KINDS).map(([id, definition]) => (
            <option key={id} value={id}>
              {definition.label}
            </option>
          ))}
        </select>
      </Setting>
      <Setting label="Help text">
        <input className={small} value={ui.description ?? ""} placeholder="Shown under the question" onChange={(e) => set({ ui: { description: e.target.value } })} />
      </Setting>
      {(textual || numeric) && (
        <Setting label="Placeholder">
          <input className={small} value={ui.placeholder ?? ""} onChange={(e) => set({ ui: { placeholder: e.target.value } })} />
        </Setting>
      )}

      <div className="flex flex-wrap gap-x-6 gap-y-2">
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" className="size-4 rounded border-slate-300 text-indigo-600" checked={required} onChange={(e) => set({ required: e.target.checked })} />
          Required
        </label>
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" className="size-4 rounded border-slate-300 text-indigo-600" checked={Boolean(ui.readOnly)} onChange={(e) => set({ ui: { readOnly: e.target.checked || undefined } })} />
          Read-only
        </label>
      </div>

      {(kind === "select" || kind === "radio" || kind === "multiselect") && (
        <Setting label="Options">
          <OptionsEditor options={ui.options ?? []} onChange={(options) => onChange(setOptions(spec, name, options))} />
        </Setting>
      )}
      {kind === "table" && (
        <>
          <Setting label="Columns">
            <ColumnsEditor spec={spec} name={name} onChange={onChange} />
          </Setting>
          <Setting label="Rows" hint="A pop-up gives each column a full-size control — better for many or long columns.">
            <TableSettings spec={spec} name={name} onChange={onChange} />
          </Setting>
        </>
      )}
      {kind === "search" && (
        <SettingGroup label="Look up in">
          <ConnectionSourceSettings
            source={ui.dataSource}
            fields={fieldOrder(spec)
              .filter((other) => other !== name)
              .map((other) => ({ name: other, label: labelOf(spec, other) }))}
            onChange={(dataSource) => set({ ui: { dataSource } })}
          />
        </SettingGroup>
      )}
      {kind === "text" && (
        <SettingGroup label="Check against a connection" hint="The value must be one the connection knows — checked as it is typed and on save.">
          <ConnectionSourceSettings source={ui.lookup} fields={[]} validator onChange={(lookup) => set({ ui: { lookup } })} />
        </SettingGroup>
      )}
      {kind === "reference" && (
        <Setting label="Links to">
          <ReferenceSettings props={ui.props} selfId={spec.id} onChange={(props) => set({ ui: { props } })} />
        </Setting>
      )}
      {textual && (
        <div className="grid grid-cols-2 gap-2">
          <Setting label="Min length">
            <input type="number" min={0} className={small} value={prop.minLength ?? ""} onChange={(e) => set({ prop: { minLength: num(e.target.value) } })} />
          </Setting>
          <Setting label="Max length">
            <input type="number" min={0} className={small} value={prop.maxLength ?? ""} onChange={(e) => set({ prop: { maxLength: num(e.target.value) } })} />
          </Setting>
        </div>
      )}
      {numeric && (
        <div className="grid grid-cols-2 gap-2">
          <Setting label="Minimum">
            <input type="number" className={small} value={prop.minimum ?? ""} onChange={(e) => set({ prop: { minimum: num(e.target.value) } })} />
          </Setting>
          <Setting label="Maximum">
            <input type="number" className={small} value={prop.maximum ?? ""} onChange={(e) => set({ prop: { maximum: num(e.target.value) } })} />
          </Setting>
        </div>
      )}
      {(kind === "images" || kind === "table") && (
        <Setting label={kind === "images" ? "Most photos" : "Most rows"}>
          <input type="number" min={1} className={small} value={prop.maxItems ?? ""} onChange={(e) => set({ prop: { maxItems: num(e.target.value) } })} />
        </Setting>
      )}

      <Setting label="Width">
        <div className="inline-flex overflow-hidden rounded-md border border-slate-300" role="group" aria-label="Width">
          {WIDTHS.map((width) => (
            <button
              key={width.id}
              type="button"
              aria-pressed={widthOf(ui.colSpan) === width.id}
              onClick={() => set({ ui: { colSpan: width.id === "full" ? undefined : width.colSpan } })}
              className={`px-3 py-1 text-sm ${widthOf(ui.colSpan) === width.id ? "bg-indigo-600 text-white" : "bg-white text-slate-700 hover:bg-slate-50"}`}
            >
              {width.label}
            </button>
          ))}
        </div>
      </Setting>

      {sectioned && (
        <Setting label="Section">
          <select className={small} value={section?.id ?? ""} onChange={(e) => onChange(moveToSection(spec, name, e.target.value))}>
            {spec.ui.steps.map((step) => (
              <option key={step.id} value={step.id}>
                {step.title ?? step.id}
              </option>
            ))}
          </select>
        </Setting>
      )}

      <Setting label="Visibility">
        <VisibilityEditor spec={spec} name={name} onChange={onChange} />
      </Setting>

      <NameInput spec={spec} name={name} onChange={(next, renamed) => { onChange(next); onSelect(renamed); }} />

      <div className="border-t border-slate-200 pt-4">
        <button
          type="button"
          className="text-sm font-medium text-red-600 hover:text-red-500"
          onClick={() => {
            onChange(removeField(spec, name));
            onSelect(null);
          }}
        >
          Delete this field
        </button>
      </div>
    </div>
  );
}
