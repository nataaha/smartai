import { useState } from "react";
import { ApiError } from "../api";
import { buttonClass, FormRuntimeProvider, humanize, primaryButtonClass, schemaAt, useFormRuntime } from "../context";
import { DisplayValue } from "../fields/DisplayValue";
import { FormRenderer } from "../FormRenderer";
import { useDeleteInstance, useInstances, useRuntime, useSaveInstance, useSubmitInstance, useTransition } from "../queries";
import type { FormValues, RuntimeForm, SubformLink } from "../types";
import { WorkflowActions } from "../WorkflowActions";
import { Modal } from "./Modal";

const linkTitle = (link: SubformLink) => link.label || humanize(link.form);

/**
 * The records of a sub-form link: a list with Add / Open / Delete, each record
 * filled in in a pop-up as an instance of the child form that belongs to this one.
 * Until this form is saved there is nothing to attach them to.
 */
export function SubformSection({ link }: { link: SubformLink }) {
  const { instanceId, readOnly, saveDraft, definition } = useFormRuntime();
  if (!instanceId) {
    return (
      <div className="rounded-md border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center text-sm text-slate-600">
        <p>Save {definition.form.name.toLowerCase()} first, then add {linkTitle(link).toLowerCase()}.</p>
        {saveDraft && !readOnly && (
          <button type="button" className={`${primaryButtonClass} mt-3`} onClick={() => void saveDraft()}>
            Save and continue
          </button>
        )}
      </div>
    );
  }
  return <SubformRecords link={link} parentId={instanceId} />;
}

function SubformRecords({ link, parentId }: { link: SubformLink; parentId: string }) {
  const runtime = useFormRuntime();
  const records = useInstances(link.form, { parentId, limit: 200 });
  // The child form for a new record here: its fields, and whether this user may add one.
  const child = useRuntime(link.form, { mode: "edit", parentId });
  const remove = useDeleteInstance(link.form);
  const [open, setOpen] = useState<{ instanceId?: string } | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const items = records.data?.items ?? [];
  const definition = child.data;
  const columns = link.columns?.length ? link.columns : (definition?.ui.fields ?? []).slice(0, 3).map((field) => field.name);
  const full = link.maxItems != null && items.length >= link.maxItems;
  const canAdd = Boolean(definition?.permissions.canEdit) && !full;
  // Records can be deleted while they are still in the state they start in.
  const deletable = (state: string) => state === definition?.workflow.state;

  return (
    // Links inside these records (a result's lab request) are siblings: records of this instance.
    <FormRuntimeProvider value={{ ...runtime, parentId }}>
      <div className="space-y-3" data-subform={link.id}>
        {link.description && <p className="text-sm text-slate-600">{link.description}</p>}
        {remove.error && (
          <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            {remove.error.message}
          </p>
        )}
        <div className="overflow-x-auto rounded-md border border-slate-200">
          <table aria-label={linkTitle(link)} className="min-w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                {columns.map((name) => (
                  <th key={name} scope="col" className="px-3 py-2 font-medium">
                    {columnTitle(definition, name)}
                  </th>
                ))}
                <th scope="col" className="px-3 py-2 font-medium">
                  Status
                </th>
                <th scope="col" className="w-0 px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {records.isLoading && (
                <tr>
                  <td colSpan={columns.length + 2} className="px-3 py-4 text-center text-slate-400">
                    Loading…
                  </td>
                </tr>
              )}
              {!records.isLoading && items.length === 0 && (
                <tr>
                  <td colSpan={columns.length + 2} className="px-3 py-4 text-center text-slate-400">
                    No {linkTitle(link).toLowerCase()} yet
                  </td>
                </tr>
              )}
              {items.map((record, index) => (
                <tr key={record.id} className="border-t border-slate-100 align-top">
                  {columns.map((name) => {
                    const field = definition?.ui.fields.find((item) => item.name === name) ?? { name };
                    return (
                      <td key={name} className="px-3 py-2">
                        <DisplayValue field={field} schema={definition ? schemaAt(definition.schema, name) : {}} value={record.data[name]} />
                      </td>
                    );
                  })}
                  <td className="px-3 py-2">
                    <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium capitalize text-slate-700">{record.state.replace(/[-_]/g, " ")}</span>
                  </td>
                  <td className="whitespace-nowrap px-2 py-1.5 text-right">
                    {confirming === record.id ? (
                      <span className="inline-flex items-center gap-1.5 text-xs text-slate-600">
                        Delete?
                        <button
                          type="button"
                          className="rounded px-2 py-1 font-medium text-red-600 hover:bg-red-50"
                          onClick={() => remove.mutate(record.id, { onSettled: () => setConfirming(null) })}
                        >
                          Yes, delete
                        </button>
                        <button type="button" className="rounded px-2 py-1 hover:bg-slate-100" onClick={() => setConfirming(null)}>
                          No
                        </button>
                      </span>
                    ) : (
                      <span className="inline-flex gap-1">
                        <button
                          type="button"
                          className="rounded px-2 py-1 text-sm font-medium text-indigo-600 hover:bg-indigo-50"
                          aria-label={`Open ${linkTitle(link).toLowerCase()} ${index + 1}`}
                          onClick={() => setOpen({ instanceId: record.id })}
                        >
                          Open
                        </button>
                        {deletable(record.state) && (
                          <button
                            type="button"
                            className="rounded px-2 py-1 text-sm font-medium text-slate-500 hover:bg-red-50 hover:text-red-600"
                            aria-label={`Delete ${linkTitle(link).toLowerCase()} ${index + 1}`}
                            onClick={() => {
                              remove.reset();
                              setConfirming(record.id);
                            }}
                          >
                            Delete
                          </button>
                        )}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {canAdd && (
            <button type="button" className={buttonClass} onClick={() => setOpen({})}>
              Add {definition?.form.name.toLowerCase() ?? "record"}
            </button>
          )}
          {full && <span className="text-xs text-slate-500">The most allowed is {link.maxItems}.</span>}
          {link.minItems ? <span className="text-xs text-slate-500">At least {link.minItems} needed before submitting.</span> : null}
        </div>
      </div>
      {open && (
        <SubformRecord formId={link.form} parentId={parentId} instanceId={open.instanceId} onClose={() => setOpen(null)} />
      )}
    </FormRuntimeProvider>
  );
}

function columnTitle(definition: RuntimeForm | undefined, name: string): string {
  const field = definition?.ui.fields.find((item) => item.name === name);
  return field?.label || (definition ? schemaAt(definition.schema, name).title : undefined) || humanize(name);
}

/** One sub-form record in a pop-up: filled in, saved, submitted, or moved on in its workflow. */
function SubformRecord({ formId, parentId, instanceId, onClose }: { formId: string; parentId: string; instanceId?: string; onClose: () => void }) {
  const [id, setId] = useState(instanceId);
  const runtime = useRuntime(formId, id ? { instanceId: id, mode: "edit" } : { parentId, mode: "edit" });
  const save = useSaveInstance(formId, { parentId });
  const submit = useSubmitInstance(formId, { parentId, onCreated: (created) => setId(created.id) });
  const transition = useTransition(formId, id ?? "");
  const [saved, setSaved] = useState<string>();

  const definition = runtime.data;
  const failure = submit.error ?? save.error;
  const fieldErrors = failure instanceof ApiError ? failure.fieldErrors : undefined;
  const title = definition ? `${id ? "" : "New "}${definition.form.name}` : "Loading…";

  async function saveDraft(data: FormValues) {
    setSaved(undefined);
    submit.reset();
    const instance = await save.mutateAsync({ instanceId: id, data });
    setId(instance.id);
    setSaved(`Saved at ${new Date(instance.updatedAt).toLocaleTimeString()}`);
  }

  async function submitRecord(data: FormValues) {
    setSaved(undefined);
    save.reset();
    const done = await submit.mutateAsync({ instanceId: id, data }).catch(() => undefined);
    if (done) onClose();
  }

  const others = (definition?.workflow.availableTransitions ?? []).filter(
    (item) => !(definition?.permissions.canEdit && item.action === "submit"),
  );

  return (
    <Modal title={title} onClose={onClose} wide>
      {runtime.isLoading && <p className="text-sm text-slate-500">Loading the form…</p>}
      {runtime.error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          Could not load the form: {runtime.error.message}
        </p>
      )}
      {definition && (
        <div className="space-y-4">
          {failure && (
            <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
              {fieldErrors ? "The server did not accept the record. Check the highlighted fields." : failure.message}
            </p>
          )}
          {saved && <p className="text-sm text-emerald-700">{saved}</p>}
          <FormRenderer
            key={formId}
            definition={definition}
            onSaveDraft={saveDraft}
            onSubmit={submitRecord}
            errors={fieldErrors}
            busy={save.isPending || submit.isPending}
          />
          {id && others.length > 0 && (
            <div className="border-t border-slate-200 pt-4">
              <WorkflowActions
                transitions={others}
                busy={transition.isPending}
                error={transition.error?.message}
                onTransition={(action, comment) => transition.mutate({ action, comment }, { onSuccess: onClose })}
              />
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
