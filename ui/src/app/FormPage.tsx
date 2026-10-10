import { useState } from "react";
import {
  ApiError,
  FormRenderer,
  useRuntime,
  useSaveInstance,
  useSubmitInstance,
  useTransition,
  useWorkflow,
  WorkflowActions,
  WorkflowHistory,
  type FormValues,
} from "../forms";
import { formDetailHref, formHref, navigate } from "./router";
import { instanceTitle, StateBadge } from "./workspace/ui";

function Workflow({ formId, instanceId, transitions }: { formId: string; instanceId: string; transitions: Parameters<typeof WorkflowActions>[0]["transitions"] }) {
  const workflow = useWorkflow(formId, instanceId);
  const transition = useTransition(formId, instanceId);
  return (
    <aside className="space-y-6 self-start rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      {transitions.length > 0 && (
        <section>
          <h2 className="mb-3 text-sm font-semibold text-slate-900">Actions</h2>
          <WorkflowActions
            transitions={transitions}
            busy={transition.isPending}
            error={transition.error?.message}
            onTransition={(action, comment) => transition.mutate({ action, comment })}
          />
        </section>
      )}
      <section>
        <h2 className="mb-3 text-sm font-semibold text-slate-900">History</h2>
        {workflow.data ? <WorkflowHistory events={workflow.data.events} /> : <p className="text-sm text-slate-500">Loading…</p>}
      </section>
    </aside>
  );
}

export function FormPage({ formId, instanceId, parentId }: { formId: string; instanceId?: string; parentId?: string }) {
  const runtime = useRuntime(formId, instanceId ? { instanceId, mode: "edit" } : { parentId, mode: "edit" });
  const save = useSaveInstance(formId, { parentId });
  const submit = useSubmitInstance(formId, { parentId, onCreated: (created) => navigate(formHref(formId, created.id)) });
  const [saved, setSaved] = useState<string>();

  if (runtime.isLoading) return <p className="text-sm text-slate-500">Loading the form…</p>;
  if (runtime.error || !runtime.data) {
    return (
      <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
        Could not load the form: {runtime.error?.message ?? "no data"}
      </p>
    );
  }

  const definition = runtime.data;
  const failure = submit.error ?? save.error;
  const fieldErrors = failure instanceof ApiError ? failure.fieldErrors : undefined;

  async function saveDraft(data: FormValues) {
    setSaved(undefined);
    submit.reset();
    const instance = await save.mutateAsync({ instanceId, data });
    setSaved(`Draft saved at ${new Date(instance.updatedAt).toLocaleTimeString()}`);
    if (!instanceId) navigate(formHref(formId, instance.id));
  }

  async function submitForm(data: FormValues) {
    setSaved(undefined);
    save.reset();
    // A rejected submit is reported through `submit.error`, not thrown at the form.
    await submit.mutateAsync({ instanceId, data }).catch(() => undefined);
  }

  return (
    <>
    {definition.parent ? (
      // A sub-form record: the way back is the record it belongs to.
      <a
        href={formHref(definition.parent.formId, definition.parent.id)}
        className="mb-3 inline-block text-xs font-medium text-slate-500 hover:text-slate-700"
      >
        ← {definition.parentFormName ?? definition.parent.formId}: {instanceTitle(definition.parent.data, definition.parent.id)}
      </a>
    ) : (
      <a href={formDetailHref(formId)} className="mb-3 inline-block text-xs font-medium text-slate-500 hover:text-slate-700">
        ← {definition.form.name}
      </a>
    )}
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs sm:p-6">
        <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold text-slate-900">{definition.form.name}</h1>
            {definition.form.description && <p className="text-sm text-slate-600">{definition.form.description}</p>}
          </div>
          <StateBadge state={definition.workflow.state} />
        </div>
        {failure && !fieldErrors && (
          <p role="alert" className="mb-4 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
            {failure.message}
          </p>
        )}
        {fieldErrors && (
          <p role="alert" className="mb-4 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
            The server did not accept the form. Check the highlighted fields.
          </p>
        )}
        {saved && <p className="mb-4 text-sm text-emerald-700">{saved}</p>}
        <FormRenderer
          definition={definition}
          onSaveDraft={saveDraft}
          onSubmit={submitForm}
          errors={fieldErrors}
          busy={save.isPending || submit.isPending}
        />
      </div>
      {instanceId && (
        <Workflow
          formId={formId}
          instanceId={instanceId}
          // While the form is editable, "submit" is the form's own button.
          transitions={definition.workflow.availableTransitions.filter(
            (transition) => !(definition.permissions.canEdit && transition.action === "submit"),
          )}
        />
      )}
    </div>
    </>
  );
}
