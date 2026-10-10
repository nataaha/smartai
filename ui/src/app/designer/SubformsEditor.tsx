/**
 * Sub-forms of the form being designed: other forms whose records belong to an
 * instance of this one (a patient profile's lab requests, results, medications).
 */
import { useFormDefinition, useForms, type FormDefinition, type SubformLink } from "../../forms";
import { inputClass } from "../../forms/context";
import { newSubformHref } from "../router";
import { Icon, ICON } from "../workspace/ui";
import { Setting } from "./FieldEditor";
import { addSubform, moveSubform, patchSubform, removeSubform, setSubformStep, subformsOf, subformStep } from "./model";

const small = `${inputClass} py-1.5`;
const num = (text: string) => (text.trim() === "" || Number.isNaN(Number(text)) ? undefined : Number(text));

function LinkEditor({ spec, link, index, onChange }: { spec: FormDefinition; link: SubformLink; index: number; onChange: (spec: FormDefinition) => void }) {
  const forms = useForms();
  const latest = forms.data?.find((form) => form.id === link.form)?.version;
  const child = useFormDefinition(link.form || undefined, latest, { enabled: Boolean(latest) });
  const set = (patch: Partial<SubformLink>) => onChange(patchSubform(spec, link.id, patch));
  const columns = link.columns ?? [];
  const fields = (child.data?.ui.fields ?? []).filter((field) => field.component !== "table" && field.component !== "image");
  const sectioned = spec.ui.layout.type !== "grid";
  const count = subformsOf(spec).length;

  return (
    <li className="space-y-3 rounded-lg border border-slate-200 bg-white p-3">
      <div className="flex items-center gap-2">
        <input aria-label={`Sub-form ${index + 1} label`} className={`${small} font-medium`} value={link.label ?? ""} placeholder="e.g. Lab requests" onChange={(e) => set({ label: e.target.value })} />
        <button type="button" aria-label="Move sub-form up" disabled={index === 0} className="rounded p-1 text-slate-500 hover:bg-slate-100 disabled:opacity-30" onClick={() => onChange(moveSubform(spec, link.id, -1))}>
          ↑
        </button>
        <button type="button" aria-label="Move sub-form down" disabled={index === count - 1} className="rounded p-1 text-slate-500 hover:bg-slate-100 disabled:opacity-30" onClick={() => onChange(moveSubform(spec, link.id, 1))}>
          ↓
        </button>
        <button type="button" aria-label="Remove sub-form" className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-red-600" onClick={() => onChange(removeSubform(spec, link.id))}>
          ×
        </button>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Setting label="Form" hint={link.form && forms.data && !latest ? <span className="text-red-600">No form with this id yet.</span> : "Each record is one of its instances."}>
          <select aria-label={`Sub-form ${index + 1} form`} className={small} value={link.form} onChange={(e) => set({ form: e.target.value, columns: [] })}>
            <option value="">Choose a form…</option>
            {link.form && !forms.data?.some((form) => form.id === link.form) && <option value={link.form}>{link.form}</option>}
            {(forms.data ?? [])
              .filter((form) => form.id !== spec.id && form.canDesign)
              .map((form) => (
                <option key={form.id} value={form.id}>
                  {form.name}
                  {form.standalone === false ? " (sub-form)" : ""}
                </option>
              ))}
          </select>
        </Setting>
        <div className="grid grid-cols-2 gap-2">
          <Setting label="At least">
            <input type="number" min={0} className={small} value={link.minItems ?? ""} onChange={(e) => set({ minItems: num(e.target.value) })} />
          </Setting>
          <Setting label="At most">
            <input type="number" min={1} className={small} value={link.maxItems ?? ""} onChange={(e) => set({ maxItems: num(e.target.value) })} />
          </Setting>
        </div>
      </div>
      {fields.length > 0 && (
        <fieldset>
          <legend className="text-sm font-medium text-slate-700">Columns in the list</legend>
          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
            {fields.map((field) => (
              <label key={field.name} className="flex items-center gap-1.5 text-xs text-slate-700">
                <input
                  type="checkbox"
                  className="size-3.5 rounded border-slate-300 text-indigo-600"
                  checked={columns.includes(field.name)}
                  onChange={(e) => set({ columns: e.target.checked ? [...columns, field.name] : columns.filter((name) => name !== field.name) })}
                />
                {field.label ?? child.data?.data.schema.properties?.[field.name]?.title ?? field.name}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {sectioned && (
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" className="size-4 rounded border-slate-300 text-indigo-600" checked={Boolean(subformStep(spec, link.id))} onChange={(e) => onChange(setSubformStep(spec, link.id, e.target.checked))} />
          Its own step
          <span className="text-xs text-slate-500">(otherwise after the other sections)</span>
        </label>
      )}
    </li>
  );
}

export function SubformsEditor({ spec, onChange, canLeave }: { spec: FormDefinition; onChange: (spec: FormDefinition) => void; canLeave: boolean }) {
  const links = subformsOf(spec);
  return (
    <section className="rounded-xl border border-slate-200 bg-slate-50/70 p-3" aria-label="Sub-forms">
      <div className="mb-2">
        <h3 className="text-sm font-semibold text-slate-900">Sub-forms</h3>
        <p className="text-xs text-slate-500">
          Records of other forms that belong to one of this form's — e.g. the lab requests of a patient. Each record has its own workflow;
          everyone who sees this record sees its sub-form records.
        </p>
      </div>
      {links.length > 0 && (
        <ul className="mb-3 space-y-2">
          {links.map((link, index) => (
            <LinkEditor key={link.id} spec={spec} link={link} index={index} onChange={onChange} />
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className="text-sm font-medium text-indigo-600 hover:text-indigo-500" onClick={() => onChange(addSubform(spec)[0])}>
          + Link an existing form
        </button>
        {canLeave ? (
          <a href={newSubformHref(spec.id)} className="inline-flex items-center gap-1 text-sm font-medium text-indigo-600 hover:text-indigo-500">
            <Icon d={ICON.plus} /> Create a new sub-form
          </a>
        ) : (
          <span className="text-xs text-slate-500">Save this form to create a new sub-form for it.</span>
        )}
      </div>
    </section>
  );
}
