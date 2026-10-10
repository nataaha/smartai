/** Workflow (states and steps, who takes each) and access (who fills in, who sees everything). */
import { useState } from "react";
import type { Authorization, FormDefinition, Transition } from "../../forms";
import { inputClass } from "../../forms/context";
import { StateBadge } from "../workspace/ui";
import { AudiencePicker } from "./AudiencePicker";
import { Setting } from "./FieldEditor";
import {
  applyPreset,
  fromAudience,
  removeState,
  renameState,
  slug,
  toAudience,
  transitionSources,
  WORKFLOW_PRESETS,
} from "./model";

const small = `${inputClass} py-1.5`;

/** An authorization edited as an audience, or a note when it is too rich for the picker. */
function Who({
  authorization,
  onChange,
  allowOwner,
  emptyLabel,
}: {
  authorization: Authorization | null | undefined;
  onChange: (authorization: Authorization | null) => void;
  allowOwner?: boolean;
  emptyLabel: string;
}) {
  const audience = toAudience(authorization);
  if (!audience) {
    return (
      <p className="rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-600">
        A custom rule (conditions on the data, or combined requirements) — edit it in the JSON tab.{" "}
        <button type="button" className="font-medium text-indigo-600" onClick={() => onChange(null)}>
          Reset
        </button>
      </p>
    );
  }
  return <AudiencePicker value={audience} onChange={(next) => onChange(fromAudience(next))} allowOwner={allowOwner} emptyLabel={emptyLabel} />;
}

function TransitionCard({
  spec,
  index,
  onChange,
}: {
  spec: FormDefinition;
  index: number;
  onChange: (spec: FormDefinition) => void;
}) {
  const transition = spec.workflow.transitions[index];
  const states = spec.workflow.states;
  const sources = transitionSources(transition);
  const editable = spec.workflow.editableStates ?? [spec.workflow.initial];
  const leavesEditable = sources.some((state) => editable.includes(state));
  // Authorizations may also live in `permissions.transitions[action]`.
  const external = spec.permissions.transitions?.[transition.action];
  const authorization = transition.authorization ?? external ?? null;

  const update = (patch: Partial<Transition>) => {
    const next = structuredClone(spec);
    next.workflow.transitions[index] = { ...transition, ...patch };
    // A per-action permission follows its action when the step is renamed.
    const moved = next.permissions.transitions?.[transition.action];
    if (patch.action && patch.action !== transition.action && moved && next.permissions.transitions) {
      next.permissions.transitions[patch.action] = moved;
      delete next.permissions.transitions[transition.action];
    }
    onChange(next);
  };
  const setWho = (value: Authorization | null) => {
    const next = structuredClone(spec);
    next.workflow.transitions[index] = { ...transition, authorization: value };
    if (next.permissions.transitions) delete next.permissions.transitions[transition.action];
    onChange(next);
  };
  const toggleSource = (state: string) => {
    const set = sources.includes(state) ? sources.filter((s) => s !== state) : [...sources, state];
    if (set.length) update({ from: set.length === 1 ? set[0] : set });
  };
  const duplicate = spec.workflow.transitions.some(
    (other, i) => i !== index && other.action === transition.action && transitionSources(other).some((s) => sources.includes(s)),
  );

  return (
    <li className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-start gap-3">
        <div className="grid min-w-0 flex-1 gap-3 sm:grid-cols-2">
          <Setting label="Button label">
            <input
              className={small}
              value={transition.label ?? ""}
              onChange={(e) => {
                const label = e.target.value;
                // The action follows the label until the form is published; `submit` keeps its meaning.
                const action = transition.action === "submit" ? "submit" : slug(label) || transition.action;
                update({ label, action });
              }}
            />
          </Setting>
          <Setting label="Moves the form to">
            <select className={small} value={transition.to} onChange={(e) => update({ to: e.target.value })}>
              {states.map((state) => (
                <option key={state} value={state}>
                  {state}
                </option>
              ))}
            </select>
          </Setting>
        </div>
        <button
          type="button"
          aria-label={`Remove step ${transition.label ?? transition.action}`}
          className="rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-red-600"
          onClick={() => {
            const next = structuredClone(spec);
            next.workflow.transitions.splice(index, 1);
            onChange(next);
          }}
        >
          ×
        </button>
      </div>
      <div className="mt-3">
        <span className="text-sm font-medium text-slate-700">Available while the form is</span>
        <div className="mt-1 flex flex-wrap gap-1.5">
          {states.map((state) => (
            <button
              key={state}
              type="button"
              aria-pressed={sources.includes(state)}
              onClick={() => toggleSource(state)}
              className={`rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${
                sources.includes(state) ? "bg-indigo-600 text-white ring-indigo-600" : "bg-white text-slate-600 ring-slate-300 hover:bg-slate-50"
              }`}
            >
              {state}
            </button>
          ))}
        </div>
      </div>
      <div className="mt-3">
        <span className="text-sm font-medium text-slate-700">Who can do it</span>
        <div className="mt-1">
          <Who
            authorization={authorization}
            onChange={setWho}
            allowOwner
            emptyLabel={leavesEditable ? "The person who started it" : "Administrators only"}
          />
        </div>
      </div>
      <label className="mt-3 flex items-center gap-2 text-sm text-slate-700">
        <input type="checkbox" className="size-4 rounded border-slate-300 text-indigo-600" checked={Boolean(transition.requireComment)} onChange={(e) => update({ requireComment: e.target.checked || undefined })} />
        Require a comment (e.g. a reason for sending it back)
      </label>
      {duplicate && <p className="mt-2 text-xs text-red-600">Two steps named “{transition.label ?? transition.action}” start from the same state; rename one.</p>}
    </li>
  );
}

function StatesEditor({ spec, onChange }: { spec: FormDefinition; onChange: (spec: FormDefinition) => void }) {
  const [adding, setAdding] = useState("");
  const editable = spec.workflow.editableStates ?? [spec.workflow.initial];
  const set = (patch: Partial<FormDefinition["workflow"]>) => onChange({ ...spec, workflow: { ...spec.workflow, ...patch } });
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead className="text-left text-xs text-slate-500">
          <tr>
            <th className="py-2 pr-3 font-medium">State</th>
            <th className="px-3 py-2 font-medium">Starts here</th>
            <th className="px-3 py-2 font-medium">Can still be edited</th>
            <th />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {spec.workflow.states.map((state) => (
            <tr key={state}>
              <td className="py-2 pr-3">
                <input
                  aria-label={`State ${state}`}
                  defaultValue={state}
                  className="w-40 rounded-md border border-transparent px-2 py-1 font-medium hover:border-slate-300 focus:border-indigo-500 focus:outline-none"
                  onBlur={(e) => {
                    const next = renameState(spec, state, e.target.value);
                    if (next === spec) e.target.value = state;
                    else onChange(next);
                  }}
                />
              </td>
              <td className="px-3 py-2">
                <input type="radio" name="initial-state" aria-label={`${state} is where a new form starts`} checked={spec.workflow.initial === state} onChange={() => set({ initial: state })} />
              </td>
              <td className="px-3 py-2">
                <input
                  type="checkbox"
                  aria-label={`${state} can still be edited`}
                  className="size-4 rounded border-slate-300 text-indigo-600"
                  checked={editable.includes(state)}
                  onChange={(e) => set({ editableStates: e.target.checked ? [...editable, state] : editable.filter((s) => s !== state) })}
                />
              </td>
              <td className="py-2 text-right">
                {state !== spec.workflow.initial && (
                  <button type="button" className="text-xs text-slate-400 hover:text-red-600" onClick={() => onChange(removeState(spec, state))}>
                    Remove
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <form
        className="mt-2 flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          const name = slug(adding);
          if (name && !spec.workflow.states.includes(name)) set({ states: [...spec.workflow.states, name] });
          setAdding("");
        }}
      >
        <input className={`${small} max-w-48`} placeholder="New state, e.g. in-review" value={adding} onChange={(e) => setAdding(e.target.value)} />
        <button type="submit" className="rounded-md border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-50">
          Add state
        </button>
      </form>
    </div>
  );
}

/** States in order, with each step drawn as an arrow between them. */
function WorkflowDiagram({ spec }: { spec: FormDefinition }) {
  return (
    <ul className="space-y-1.5 text-sm">
      {spec.workflow.transitions.map((transition, index) => (
        <li key={index} className="flex flex-wrap items-center gap-2">
          <span className="flex flex-wrap gap-1">
            {transitionSources(transition).map((state) => (
              <StateBadge key={state} state={state} />
            ))}
          </span>
          <span className="text-slate-400">—</span>
          <span className="font-medium text-slate-700">{transition.label ?? transition.action}</span>
          <span className="text-slate-400">→</span>
          <StateBadge state={transition.to} />
        </li>
      ))}
    </ul>
  );
}

export function WorkflowEditor({ spec, onChange }: { spec: FormDefinition; onChange: (spec: FormDefinition) => void }) {
  return (
    <div className="space-y-8">
      <section>
        <h3 className="text-sm font-semibold text-slate-900">Start from a pattern</h3>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          {WORKFLOW_PRESETS.map((preset) => (
            <button
              key={preset.id}
              type="button"
              onClick={() => onChange(applyPreset(spec, preset))}
              className="rounded-lg border border-slate-200 bg-white p-4 text-left hover:border-indigo-300 hover:shadow-sm"
            >
              <span className="block text-sm font-semibold text-slate-900">{preset.label}</span>
              <span className="mt-1 block text-xs text-slate-600">{preset.description}</span>
            </button>
          ))}
        </div>
      </section>

      <section className="rounded-lg border border-slate-200 bg-slate-50/60 p-4">
        <h3 className="mb-3 text-sm font-semibold text-slate-900">How a submission moves</h3>
        <WorkflowDiagram spec={spec} />
      </section>

      <section>
        <h3 className="text-sm font-semibold text-slate-900">States</h3>
        <p className="mt-1 text-xs text-slate-500">Where a submission can be. Answers can only change in the editable states.</p>
        <div className="mt-3">
          <StatesEditor spec={spec} onChange={onChange} />
        </div>
      </section>

      <section>
        <h3 className="text-sm font-semibold text-slate-900">Steps</h3>
        <p className="mt-1 text-xs text-slate-500">
          Each step is a button on the submission for the people allowed to take it. Roles and groups are those of your Casdoor organisation.
        </p>
        <ul className="mt-3 space-y-3">
          {spec.workflow.transitions.map((_, index) => (
            <TransitionCard key={index} spec={spec} index={index} onChange={onChange} />
          ))}
        </ul>
        <button
          type="button"
          className="mt-3 text-sm font-medium text-indigo-600 hover:text-indigo-500"
          onClick={() => {
            const next = structuredClone(spec);
            const states = next.workflow.states;
            let action = "next-step";
            for (let n = 2; next.workflow.transitions.some((t) => t.action === action); n += 1) action = `next-step-${n}`;
            next.workflow.transitions.push({ from: states[1] ?? states[0], to: states.at(-1) ?? states[0], action, label: "Next step" });
            onChange(next);
          }}
        >
          + Add step
        </button>
      </section>
    </div>
  );
}

export function AccessEditor({ spec, onChange }: { spec: FormDefinition; onChange: (spec: FormDefinition) => void }) {
  const set = (key: "create" | "view" | "edit", value: Authorization | null) =>
    onChange({ ...spec, permissions: { ...spec.permissions, [key]: value } });
  return (
    <div className="space-y-8">
      <p className="rounded-md border border-indigo-100 bg-indigo-50 px-4 py-3 text-sm text-indigo-900">
        Access is granted by Casdoor roles and groups of your organisation. Add or remove people from a role or group in Casdoor and their
        access here follows — no need to change the form.
      </p>
      <section>
        <h3 className="text-sm font-semibold text-slate-900">Who can fill it in</h3>
        <p className="mt-1 mb-3 text-xs text-slate-500">People who see this form in their navigation and can start a new submission.</p>
        <Who authorization={spec.permissions.create} onChange={(value) => set("create", value)} emptyLabel="Everyone in the organisation" />
      </section>
      <section>
        <h3 className="text-sm font-semibold text-slate-900">Who sees every submission</h3>
        <p className="mt-1 mb-3 text-xs text-slate-500">Everyone else sees only their own. Leave empty to give this to whoever can take a review step.</p>
        <Who authorization={spec.permissions.view} onChange={(value) => set("view", value)} emptyLabel="The reviewers named in the workflow" />
      </section>
      <section>
        <h3 className="text-sm font-semibold text-slate-900">Who can change answers</h3>
        <p className="mt-1 mb-3 text-xs text-slate-500">Only while a submission is in an editable state.</p>
        <Who authorization={spec.permissions.edit} onChange={(value) => set("edit", value)} allowOwner emptyLabel="The person who started it" />
      </section>
    </div>
  );
}
