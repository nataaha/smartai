/** Test support: the server's sample form as the runtime projection it would serve. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Rule, RuntimeForm, UIField } from "./types";

const sample = JSON.parse(
  readFileSync(resolve(__dirname, "../../../smartai/server/forms/spec/sample_form.json"), "utf8"),
);

export function sampleRuntime(overrides: Partial<RuntimeForm> = {}): RuntimeForm {
  const fields: UIField[] = [];
  const steps = sample.ui.steps.map((step: { id: string; title: string; component?: string; fields?: UIField[] }) => {
    fields.push(...(step.fields ?? []).map(({ ui, ...field }: UIField & { ui?: object }) => ({ ...field, props: { ...ui, ...field.props } })));
    return { id: step.id, title: step.title, component: step.component, fields: (step.fields ?? []).map((field) => field.name) };
  });
  const rules: Rule[] = [...sample.rules];
  for (const field of fields) {
    if (field.visibleWhen) rules.push({ id: `field:${field.name}:visibility`, type: "visibility", target: field.name, when: field.visibleWhen });
    if (field.behavior) rules.push({ id: `field:${field.name}:behavior`, type: "calculation", target: field.name, ...field.behavior });
  }
  return {
    form: { id: sample.id, version: 1, status: "published", formEngine: "1.0", name: sample.metadata.name },
    schema: sample.data.schema,
    ui: { layout: sample.ui.layout, fields, steps },
    rules,
    lookups: sample.dataSources,
    workflow: { state: "draft", states: sample.workflow.states, availableTransitions: [{ action: "submit", label: "Submit", to: "submitted", requireComment: false }] },
    permissions: { canView: true, canEdit: true, canSubmit: true, actions: { submit: true } },
    context: { user: { id: "ada", roles: [], groups: [], isAdmin: false }, mode: "edit" },
    instance: null,
    data: {},
    ...overrides,
  };
}
