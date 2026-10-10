/**
 * The form builder (designers and administrators): fields and sections, workflow,
 * access, a live preview and the raw definition. It saves through `POST|PUT /forms`
 * and publishes through `/forms/{id}/versions/{v}/publish`; the server validates
 * the whole definition and keeps published versions immutable.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import {
  ApiError,
  FormRenderer,
  formKeys,
  useFormDefinition,
  useForms,
  useFormsClient,
  useMe,
  type FormDefinition,
  type Rule,
  type RuntimeForm,
} from "../../forms";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { builderHref, designHref, formDetailHref, navigate } from "../router";
import { EmptyState, ErrorNote, Icon, ICON, Loading, StateBadge } from "../workspace/ui";
import { FieldEditor, Setting } from "./FieldEditor";
import {
  addField,
  addSection,
  addSubform,
  checkSpec,
  FIELD_KINDS,
  fieldOrder,
  getField,
  labelOf,
  moveField,
  moveSection,
  patchSection,
  removeSection,
  setLayout,
  slug,
  subformsOf,
  TEMPLATES,
  type FieldKind,
} from "./model";
import { SubformsEditor } from "./SubformsEditor";
import { AccessEditor, WorkflowEditor } from "./WorkflowEditor";

type Tab = "fields" | "workflow" | "access" | "preview" | "json";
const TABS: [Tab, string][] = [
  ["fields", "Fields"],
  ["workflow", "Workflow"],
  ["access", "Access"],
  ["preview", "Preview"],
  ["json", "JSON"],
];

const small = `${inputClass} py-1.5`;

// ── canvas ────────────────────────────────────────────────────────────────────

function FieldRow({ spec, name, selected, onSelect, onChange }: { spec: FormDefinition; name: string; selected: boolean; onSelect: () => void; onChange: (spec: FormDefinition) => void }) {
  const field = getField(spec, name);
  if (!field) return null;
  const kind = field.kind === "custom" ? field.ui.component : FIELD_KINDS[field.kind].label;
  return (
    <li
      className={`group flex items-center gap-2 rounded-lg border px-3 py-2.5 transition ${
        selected ? "border-indigo-400 bg-indigo-50/60 ring-2 ring-indigo-100" : "border-slate-200 bg-white hover:border-slate-300"
      }`}
    >
      <button type="button" onClick={onSelect} className="min-w-0 flex-1 text-left">
        <span className="block truncate text-sm font-medium text-slate-900">
          {labelOf(spec, name)}
          {field.required && <span className="ml-0.5 text-red-500">*</span>}
        </span>
        <span className="block truncate text-xs text-slate-500">
          {kind}
          {field.ui.visibleWhen != null && " · conditional"}
          {field.ui.readOnly && " · read-only"}
        </span>
      </button>
      <div className="flex shrink-0 opacity-60 group-hover:opacity-100">
        <button type="button" aria-label={`Move ${name} up`} className="rounded p-1 text-slate-500 hover:bg-slate-100" onClick={() => onChange(moveField(spec, name, -1))}>
          ↑
        </button>
        <button type="button" aria-label={`Move ${name} down`} className="rounded p-1 text-slate-500 hover:bg-slate-100" onClick={() => onChange(moveField(spec, name, 1))}>
          ↓
        </button>
      </div>
    </li>
  );
}

function Palette({ onAdd }: { onAdd: (kind: Exclude<FieldKind, "custom">) => void }) {
  return (
    <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
      {Object.entries(FIELD_KINDS).map(([kind, definition]) => (
        <button
          key={kind}
          type="button"
          onClick={() => onAdd(kind as Exclude<FieldKind, "custom">)}
          className="rounded-md border border-slate-200 bg-white px-2.5 py-2 text-left hover:border-indigo-300 hover:bg-indigo-50/40"
        >
          <span className="block text-xs font-semibold text-slate-800">+ {definition.label}</span>
          <span className="block text-[11px] text-slate-500">{definition.hint}</span>
        </button>
      ))}
    </div>
  );
}

function FieldsTab({ spec, onChange, canLeave }: { spec: FormDefinition; onChange: (spec: FormDefinition) => void; canLeave: boolean }) {
  const [selected, setSelected] = useState<string | null>(() => fieldOrder(spec)[0] ?? null);
  const [target, setTarget] = useState<string | undefined>();
  const sectioned = spec.ui.layout.type !== "grid";
  const add = (kind: Exclude<FieldKind, "custom">) => {
    const [next, name] = addField(spec, kind, target);
    onChange(next);
    setSelected(name);
  };
  const rows = (names: string[]) => (
    <ul className="space-y-1.5">
      {names.map((name) => (
        <FieldRow key={name} spec={spec} name={name} selected={selected === name} onSelect={() => setSelected(name)} onChange={onChange} />
      ))}
    </ul>
  );

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
      <div className="space-y-5">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm font-medium text-slate-700">Layout</span>
          <div className="inline-flex overflow-hidden rounded-md border border-slate-300" role="group" aria-label="Layout">
            {(
              [
                ["grid", "Single page"],
                ["stepper", "Steps"],
                ["tabs", "Tabs"],
              ] as const
            ).map(([type, label]) => (
              <button
                key={type}
                type="button"
                aria-pressed={spec.ui.layout.type === type}
                onClick={() => onChange(setLayout(spec, type))}
                className={`px-3 py-1 text-sm ${spec.ui.layout.type === type ? "bg-indigo-600 text-white" : "bg-white text-slate-700 hover:bg-slate-50"}`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {sectioned ? (
          <div className="space-y-4">
            {spec.ui.steps.map((step, index) => (
              <section
                key={step.id}
                className={`rounded-xl border bg-slate-50/70 p-3 ${target === step.id ? "border-indigo-300" : "border-slate-200"}`}
                onFocusCapture={() => setTarget(step.id)}
              >
                <div className="mb-2 flex items-center gap-2">
                  <span className="grid size-6 shrink-0 place-items-center rounded-full bg-indigo-600 text-xs font-semibold text-white">{index + 1}</span>
                  <input
                    aria-label={`Section ${index + 1} title`}
                    className="min-w-0 flex-1 rounded-md border border-transparent bg-transparent px-2 py-1 text-sm font-semibold text-slate-900 hover:border-slate-300 focus:border-indigo-500 focus:bg-white focus:outline-none"
                    value={step.title ?? ""}
                    onChange={(e) => onChange(patchSection(spec, step.id, { title: e.target.value }))}
                  />
                  {step.component !== "subform" && (
                    <label className="flex items-center gap-1 text-xs text-slate-500" title="Show a read-only summary of every answer instead of fields">
                      <input type="checkbox" checked={step.component === "review"} onChange={(e) => onChange(patchSection(spec, step.id, { component: e.target.checked ? "review" : null }))} />
                      Summary
                    </label>
                  )}
                  <button type="button" aria-label="Move section up" className="rounded p-1 text-slate-500 hover:bg-white" onClick={() => onChange(moveSection(spec, step.id, -1))}>
                    ↑
                  </button>
                  <button type="button" aria-label="Move section down" className="rounded p-1 text-slate-500 hover:bg-white" onClick={() => onChange(moveSection(spec, step.id, 1))}>
                    ↓
                  </button>
                  {spec.ui.steps.length > 1 && (
                    <button type="button" aria-label="Remove section" className="rounded p-1 text-slate-400 hover:bg-white hover:text-red-600" onClick={() => onChange(removeSection(spec, step.id))}>
                      ×
                    </button>
                  )}
                </div>
                {step.component === "review" ? (
                  <p className="px-2 py-1 text-xs text-slate-500">Shows every answer for a final check before submitting.</p>
                ) : step.component === "subform" ? (
                  <p className="px-2 py-1 text-xs text-slate-500">
                    Sub-form: the {(subformsOf(spec).find((link) => link.id === step.subform)?.label ?? "linked").toLowerCase()} records, with add, open and
                    delete. Set it up under Sub-forms below.
                  </p>
                ) : step.fields.length ? (
                  rows(step.fields)
                ) : (
                  <p className="px-2 py-1 text-xs text-slate-500">No fields yet — select this section and add one below.</p>
                )}
                {step.component !== "subform" && step.component !== "review" && (
                  <button type="button" className="mt-2 px-2 text-xs font-medium text-indigo-600 hover:text-indigo-500" onClick={() => setTarget(step.id)}>
                    {target === step.id ? "New fields go here" : "Add fields here"}
                  </button>
                )}
              </section>
            ))}
            <button type="button" className={buttonClass} onClick={() => onChange(addSection(spec, `Section ${spec.ui.steps.length + 1}`))}>
              <Icon d={ICON.plus} /> Add section
            </button>
          </div>
        ) : spec.ui.fields.length ? (
          rows(fieldOrder(spec))
        ) : (
          <EmptyState title="No fields yet">Add the first question from the palette below.</EmptyState>
        )}

        <div className="rounded-xl border border-dashed border-slate-300 p-3">
          <p className="mb-2 text-xs font-semibold tracking-wider text-slate-500 uppercase">
            Add a field{sectioned && target ? ` to “${spec.ui.steps.find((s) => s.id === target)?.title ?? target}”` : ""}
          </p>
          <Palette onAdd={add} />
        </div>

        <SubformsEditor spec={spec} onChange={onChange} canLeave={canLeave} />
      </div>

      <aside className="lg:sticky lg:top-6 lg:self-start">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          {selected && getField(spec, selected) ? (
            <>
              <h3 className="mb-4 text-sm font-semibold text-slate-900">Field settings</h3>
              <FieldEditor spec={spec} name={selected} onChange={onChange} onSelect={setSelected} />
            </>
          ) : (
            <p className="text-sm text-slate-500">Select a field to change it.</p>
          )}
        </div>
      </aside>
    </div>
  );
}

// ── details, preview, JSON ────────────────────────────────────────────────────

function DetailsBar({ spec, onChange, isNew }: { spec: FormDefinition; onChange: (spec: FormDefinition) => void; isNew: boolean }) {
  const [idTouched, setIdTouched] = useState(false);
  const meta = spec.metadata;
  const setMeta = (patch: Partial<FormDefinition["metadata"]>) => onChange({ ...spec, metadata: { ...meta, ...patch } });
  return (
    <div className="grid gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-xs sm:grid-cols-2 lg:grid-cols-4">
      <Setting label="Name">
        <input
          className={small}
          value={meta.name}
          onChange={(e) => {
            const name = e.target.value;
            // Until saved, the id follows the name unless the designer set one.
            onChange({ ...spec, metadata: { ...meta, name }, ...(isNew && !idTouched ? { id: slug(name) } : {}) });
          }}
        />
      </Setting>
      <Setting label="Form id" hint={isNew ? "Used in links and exports. Fixed once saved." : undefined}>
        <input
          className={`${small} font-mono`}
          value={spec.id}
          disabled={!isNew}
          onChange={(e) => {
            setIdTouched(true);
            onChange({ ...spec, id: e.target.value.toLowerCase() });
          }}
        />
      </Setting>
      <Setting label="Category" hint="Groups forms in the navigation.">
        <input className={small} value={meta.category ?? ""} placeholder="e.g. infrastructure" onChange={(e) => setMeta({ category: e.target.value || null })} />
      </Setting>
      <Setting label="Tags" hint="Comma separated.">
        <input
          className={small}
          value={meta.tags.join(", ")}
          onChange={(e) => setMeta({ tags: e.target.value.split(",").map((tag) => tag.trim()).filter(Boolean) })}
        />
      </Setting>
      <div className="sm:col-span-2 lg:col-span-3">
        <Setting label="Description">
          <input className={small} value={meta.description ?? ""} placeholder="What is this form for?" onChange={(e) => setMeta({ description: e.target.value || null })} />
        </Setting>
      </div>
      <label className="flex items-start gap-2 self-end pb-1 text-sm text-slate-700" title="It is not offered on its own; people add its records from the form it belongs to">
        <input
          type="checkbox"
          className="mt-0.5 size-4 rounded border-slate-300 text-indigo-600"
          checked={spec.standalone === false}
          onChange={(e) => onChange({ ...spec, standalone: e.target.checked ? false : undefined })}
        />
        Only filled in as part of another form (a sub-form)
      </label>
    </div>
  );
}

/** The rules the server compiles from `rules` plus each field's `visibleWhen` / `behavior`. */
function compiledRules(spec: FormDefinition): Rule[] {
  const rules = spec.rules.filter((rule) => rule.enabled !== false);
  for (const field of spec.ui.fields) {
    if (field.visibleWhen != null) rules.push({ id: `field:${field.name}:visibility`, type: "visibility", target: field.name, when: field.visibleWhen });
    if (field.behavior) {
      rules.push({ id: `field:${field.name}:behavior`, type: "calculation", target: field.name, expression: field.behavior.expression, mode: field.behavior.mode });
    }
  }
  return rules.sort((a, b) => (b.priority ?? 0) - (a.priority ?? 0));
}

function Preview({ spec }: { spec: FormDefinition }) {
  const me = useMe();
  const [result, setResult] = useState<string | null>(null);
  const definition: RuntimeForm = useMemo(
    () => ({
      form: { id: spec.id || "preview", version: spec.version ?? 1, status: "draft", formEngine: spec.formEngine, name: spec.metadata.name, description: spec.metadata.description },
      schema: spec.data.schema,
      ui: spec.ui,
      rules: compiledRules(spec),
      lookups: spec.dataSources ?? {},
      workflow: { state: spec.workflow.initial, states: spec.workflow.states, availableTransitions: [] },
      permissions: { canView: true, canEdit: true, canSubmit: true, actions: {} },
      context: { user: me.data?.user ?? { id: "preview", roles: [], groups: [], isAdmin: false }, mode: "edit" },
      data: {},
    }),
    [spec, me.data],
  );
  return (
    <div className="mx-auto max-w-3xl">
      <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-800">
        Preview — nothing is saved. Rules and validation behave as they will for people filling it in.
      </p>
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs sm:p-6">
        <h2 className="text-xl font-semibold text-slate-900">{spec.metadata.name || "Untitled form"}</h2>
        {spec.metadata.description && <p className="mt-1 mb-6 text-sm text-slate-600">{spec.metadata.description}</p>}
        <FormRenderer
          key={JSON.stringify(spec.ui) + JSON.stringify(spec.data.schema)}
          definition={definition}
          onSubmit={(data) => setResult(JSON.stringify(data, null, 2))}
        />
        {result && (
          <div className="mt-6">
            <p className="text-sm font-medium text-emerald-700">Valid. This is what would be stored:</p>
            <pre className="mt-2 max-h-72 overflow-auto rounded-md bg-slate-900 p-3 text-xs text-slate-100">{result}</pre>
          </div>
        )}
      </div>
    </div>
  );
}

function JsonTab({ spec, onChange }: { spec: FormDefinition; onChange: (spec: FormDefinition) => void }) {
  const [text, setText] = useState(() => JSON.stringify(spec, null, 2));
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setText(JSON.stringify(spec, null, 2)), [spec]);
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-600">
        The whole definition in the Form Definition Language — for rules, calculations and conditions the visual editor does not cover.
      </p>
      <textarea
        aria-label="Form definition JSON"
        spellCheck={false}
        className="h-[32rem] w-full rounded-lg border border-slate-300 bg-slate-950 p-3 font-mono text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      {error && <ErrorNote error={error} />}
      <div className="flex gap-2">
        <button
          type="button"
          className={primaryButtonClass}
          onClick={() => {
            try {
              const parsed = JSON.parse(text) as FormDefinition;
              if (!parsed.data?.schema || !parsed.ui || !parsed.metadata) throw new Error("A definition needs metadata, data.schema and ui.");
              onChange({
                ...parsed,
                rules: parsed.rules ?? [],
                permissions: parsed.permissions ?? {},
                ui: { ...parsed.ui, steps: parsed.ui.steps ?? [], fields: parsed.ui.fields ?? [] },
              });
              setError(null);
            } catch (caught) {
              setError(caught instanceof Error ? caught.message : "Not valid JSON.");
            }
          }}
        >
          Apply
        </button>
        <button type="button" className={buttonClass} onClick={() => setText(JSON.stringify(spec, null, 2))}>
          Discard changes
        </button>
      </div>
    </div>
  );
}

// ── the page ──────────────────────────────────────────────────────────────────

function Builder({ initial, isNew, initialTab, parentOf }: { initial: FormDefinition; isNew: boolean; initialTab?: string; parentOf?: string }) {
  const client = useFormsClient();
  const queryClient = useQueryClient();
  const [spec, setSpec] = useState(initial);
  const [saved, setSaved] = useState<FormDefinition | null>(isNew ? null : initial);
  const [tab, setTab] = useState<Tab>(() => TABS.find(([key]) => key === initialTab)?.[0] ?? "fields");
  const [busy, setBusy] = useState<"save" | "publish" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const dirty = !saved || JSON.stringify(saved) !== JSON.stringify(spec);
  const problems = checkSpec(spec);
  const published = saved?.status === "published";

  // Leaving with unsaved changes asks first.
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  async function persist(): Promise<FormDefinition> {
    const result = saved ? await client.saveForm(spec.id, spec) : await client.createForm(spec);
    setSpec(result);
    setSaved(result);
    queryClient.setQueryData(formKeys.definition(result.id, result.version), result);
    await queryClient.invalidateQueries({ queryKey: formKeys.list() });
    if (isNew) window.history.replaceState(null, "", builderHref(result.id));
    if (parentOf && !saved) setNotice(await linkToParent(result));
    return result;
  }

  /** A new sub-form: add it to the form it was created from (as that form's next draft). */
  async function linkToParent(child: FormDefinition): Promise<string> {
    const version = (await client.listForms()).find((form) => form.id === parentOf)?.version;
    const parent = await client.getForm(parentOf!, version);
    if (subformsOf(parent).some((link) => link.form === child.id)) return "";
    const [next] = addSubform(parent, child.id, child.metadata.name);
    const stored = await client.saveForm(parent.id, next);
    queryClient.setQueryData(formKeys.definition(stored.id, stored.version), stored);
    await queryClient.invalidateQueries({ queryKey: formKeys.list() });
    return `Linked to “${parent.metadata.name}” as a sub-form (its draft v${stored.version}). Publish both to use it.`;
  }

  async function run(kind: "save" | "publish") {
    setBusy(kind);
    setError(null);
    setNotice(null);
    try {
      let current = dirty || !saved ? await persist() : saved;
      if (kind === "publish") {
        current = await client.publishForm(current.id, current.version ?? 1);
        setSpec(current);
        setSaved(current);
        queryClient.setQueryData(formKeys.definition(current.id, current.version), current);
        await queryClient.invalidateQueries({ queryKey: formKeys.list() });
        setNotice(`Version ${current.version} is published. People with access now see it in their navigation.`);
      } else {
        setNotice((notice) => [`Draft v${current.version} saved.`, notice].filter(Boolean).join(" "));
      }
    } catch (caught) {
      const message = caught instanceof ApiError ? caught.message : caught instanceof Error ? caught.message : "Saving failed.";
      setError(message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <a href={designHref} className="text-xs font-medium text-slate-500 hover:text-slate-700">
            ← Form builder
          </a>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <h1 className="truncate text-2xl font-semibold tracking-tight text-slate-900">{spec.metadata.name || "Untitled form"}</h1>
            {saved ? <StateBadge state={saved.status ?? "draft"} /> : <StateBadge state="new" />}
            {saved?.version && <span className="text-xs text-slate-500">v{saved.version}</span>}
            {dirty && <span className="text-xs font-medium text-amber-700">Unsaved changes</span>}
          </div>
          {published && dirty && (
            <p className="mt-1 text-xs text-slate-500">Saving starts draft v{(saved?.version ?? 1) + 1}; v{saved?.version} stays live until you publish.</p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {saved && (
            <a href={formDetailHref(saved.id)} className={buttonClass}>
              Open form
            </a>
          )}
          <button type="button" className={buttonClass} disabled={busy !== null || problems.length > 0 || (!dirty && Boolean(saved))} onClick={() => run("save")}>
            {busy === "save" ? "Saving…" : "Save draft"}
          </button>
          <button
            type="button"
            className={primaryButtonClass}
            disabled={busy !== null || problems.length > 0 || (published && !dirty)}
            onClick={() => run("publish")}
          >
            {busy === "publish" ? "Publishing…" : "Publish"}
          </button>
        </div>
      </div>

      {problems.length > 0 && (
        <ul className="mb-4 list-inside list-disc rounded-md border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-800">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
      {error && (
        <div className="mb-4">
          <ErrorNote error={error} />
        </div>
      )}
      {notice && <p className="mb-4 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2 text-sm text-emerald-800">{notice}</p>}

      <DetailsBar spec={spec} onChange={setSpec} isNew={!saved} />

      <div role="tablist" className="mt-6 mb-5 flex gap-1 overflow-x-auto border-b border-slate-200">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            role="tab"
            type="button"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium whitespace-nowrap ${tab === key ? "border-indigo-600 text-indigo-700" : "border-transparent text-slate-500 hover:text-slate-800"}`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "fields" && <FieldsTab spec={spec} onChange={setSpec} canLeave={Boolean(saved) && !dirty} />}
      {tab === "workflow" && <WorkflowEditor spec={spec} onChange={setSpec} />}
      {tab === "access" && <AccessEditor spec={spec} onChange={setSpec} />}
      {tab === "preview" && <Preview spec={spec} />}
      {tab === "json" && <JsonTab spec={spec} onChange={setSpec} />}
    </div>
  );
}

function TemplatePicker() {
  return (
    <div>
      <a href={designHref} className="text-xs font-medium text-slate-500 hover:text-slate-700">
        ← Form builder
      </a>
      <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">New form</h1>
      <p className="mt-1 text-sm text-slate-600">Start from a template; everything can be changed afterwards.</p>
      <ul className="mt-6 grid gap-4 sm:grid-cols-2">
        {TEMPLATES.map((template) => (
          <li key={template.id}>
            <button
              type="button"
              onClick={() => navigate(builderHref(undefined, template.id))}
              className="h-full w-full rounded-xl border border-slate-200 bg-white p-5 text-left shadow-xs transition hover:border-indigo-300 hover:shadow-md"
            >
              <span className="block text-base font-semibold text-slate-900">{template.label}</span>
              <span className="mt-1 block text-sm text-slate-600">{template.description}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** A blank form that is only filled in from `parentOf`. */
function subformDraft(parentOf: string, parentName: string | undefined): FormDefinition {
  const spec = TEMPLATES[0].build();
  spec.metadata.name = `${parentName ?? parentOf} record`;
  spec.metadata.description = `Filled in from ${parentName ?? parentOf}.`;
  spec.standalone = false;
  return spec;
}

export function FormBuilderPage({ formId, template, tab, parentOf }: { formId?: string; template?: string; tab?: string; parentOf?: string }) {
  const me = useMe();
  const forms = useForms();
  // The latest version, draft included: what a designer continues from.
  const latest = forms.data?.find((form) => form.id === formId)?.version;
  const definition = useFormDefinition(formId, latest, { enabled: Boolean(latest) });
  if (me.data && !me.data.capabilities.design) {
    return <EmptyState title="You can't design forms">Ask an administrator to give you the form designer role in Casdoor.</EmptyState>;
  }
  if (!formId && parentOf) {
    if (forms.isLoading) return <Loading />;
    const parentName = forms.data?.find((form) => form.id === parentOf)?.name;
    return <Builder key={`sub:${parentOf}`} initial={subformDraft(parentOf, parentName)} isNew parentOf={parentOf} />;
  }
  if (!formId) {
    const chosen = TEMPLATES.find((item) => item.id === template);
    return chosen ? <Builder key={chosen.id} initial={chosen.build()} isNew /> : <TemplatePicker />;
  }
  if (forms.isLoading || definition.isLoading) return <Loading label="Loading the form…" />;
  if (forms.data && !latest) return <ErrorNote error="Form not found, or you cannot change it." />;
  if (definition.error || !definition.data) return <ErrorNote error={definition.error ?? "Form not found."} />;
  return <Builder key={`${formId}@${latest}`} initial={definition.data} isNew={false} initialTab={tab} />;
}
