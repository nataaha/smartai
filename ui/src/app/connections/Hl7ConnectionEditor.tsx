/**
 * Create or edit an HL7 v2 connection: the sender as the MLLP listener recognises
 * it (MSH-3 sending application / MSH-4 facility, the addresses it may connect
 * from), the message types it may send, and whether to keep each message as
 * received. "Test" checks a pasted message against the connection and shows the
 * rows it would give — nothing is stored.
 */
import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm, type UseFormReturn } from "react-hook-form";
import {
  fromHl7Connection,
  hl7DefaultValues,
  hl7FormSchema,
  toHl7Create,
  toHl7Spec,
  toHl7Update,
  useConnectionsMe,
  useSaveConnection,
  useTestConnection,
  type ConnectionTestResult,
  type Hl7Connection,
  type Hl7FormOutput,
  type Hl7FormValues,
} from "../../connections";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { connectionHref, connectionsHref, navigate } from "../router";
import { ErrorNote } from "../workspace/ui";
import { Field, Section, UsageFields, wide } from "./formParts";

type Form = UseFormReturn<Hl7FormValues, unknown, Hl7FormOutput>;

function Hl7TestResult({ result }: { result: ConnectionTestResult }) {
  const [summary, ...rows] = result.sample as Record<string, unknown>[];
  if (!result.ok) {
    return (
      <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
        Test failed: {result.error}
      </p>
    );
  }
  return (
    <div className="space-y-2 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900" role="status">
      <p>
        The listener would accept {String(summary?.type ?? "")} {String(summary?.control_id ?? "")} and store {result.records} row
        {result.records === 1 ? "" : "s"}.
      </p>
      <pre className="max-h-64 overflow-auto rounded bg-white p-3 text-xs text-slate-800">{JSON.stringify(rows, null, 2)}</pre>
    </div>
  );
}

export function Hl7Editor({ connection, canTest }: { connection?: Hl7Connection; canTest: boolean }) {
  const form: Form = useForm<Hl7FormValues, unknown, Hl7FormOutput>({
    resolver: zodResolver(hl7FormSchema),
    defaultValues: connection ? fromHl7Connection(connection) : hl7DefaultValues(),
  });
  const save = useSaveConnection(connection?.id);
  const tester = useTestConnection(connection?.id);
  const me = useConnectionsMe();
  const [sample, setSample] = useState("");
  const register = form.register;
  const usage = form.watch("usage");

  const onSubmit = form.handleSubmit((values) => {
    save.mutate(connection ? toHl7Update(values) : toHl7Create(values), {
      onSuccess: (saved) => navigate(connectionHref(saved.id)),
    });
  });

  const runTest = async () => {
    if (!(await form.trigger())) return;
    const values = hl7FormSchema.parse(form.getValues());
    // Segments are separated by carriage returns; a pasted message usually has newlines.
    tester.mutate({ type: "hl7v2", spec: toHl7Spec(values), sample_message: sample.replace(/\r?\n/g, "\r") });
  };

  return (
    <form onSubmit={onSubmit} className="space-y-6" noValidate>
      <Section
        title="Connection"
        description={
          <>
            The sender pushes messages over MLLP to{" "}
            {me.data?.hl7_listener ? <code>{me.data.hl7_listener}</code> : "the HL7 v2 listener (hl7.port, default 2575)"}; each is
            acknowledged once it is stored.
          </>
        }
      >
        <Field form={form} name="name" label="Name">
          <input className={inputClass} {...register("name")} />
        </Field>
        <Field form={form} name="description" label="Description">
          <input className={inputClass} {...register("description")} />
        </Field>
        <UsageFields form={form} register={register} indexable={usage !== "forms"} />
        {!connection && (
          <label className="flex items-center gap-2 self-end pb-2 text-sm text-slate-700">
            <input type="checkbox" {...register("active")} /> Accept messages when saved
          </label>
        )}
      </Section>

      <Section
        title="Sender"
        description="Messages are matched to this connection by their MSH header; others are rejected (AR). Leave application and facility empty to receive from any application, site or device."
      >
        <Field form={form} name="sending_application" label="Sending application (MSH-3)" hint="Empty: any application.">
          <input className={inputClass} placeholder="LABSYS" {...register("sending_application")} />
        </Field>
        <Field form={form} name="sending_facility" label="Sending facility (MSH-4)" hint="Empty: any facility.">
          <input className={inputClass} placeholder="GULU-RRH" {...register("sending_facility")} />
        </Field>
        <Field form={form} name="allowed_peers" label="Allowed addresses" hint="IPs or networks (10.1.0.0/16), one per line. Empty: any.">
          <textarea rows={3} className={`${inputClass} font-mono`} {...register("allowed_peers")} />
        </Field>
        <Field form={form} name="message_types" label="Message types" hint="ADT or ORU^R01, one per line. Empty: every type.">
          <textarea rows={3} className={`${inputClass} font-mono`} {...register("message_types")} />
        </Field>
        <label className={`${wide} flex items-center gap-2 text-sm text-slate-700`}>
          <input type="checkbox" {...register("store_raw")} /> Keep each message as received (besides its parsed segments)
        </label>
      </Section>

      {canTest && (
        <Section title="Test with a message" description="Paste a message the sender would send; nothing is stored.">
          <div className={wide}>
            <label className="block">
              <span className="mb-1 block text-sm font-medium text-slate-700">Sample message</span>
              <textarea
                rows={6}
                className={`${inputClass} font-mono text-xs`}
                placeholder={"MSH|^~\\&|LABSYS|GULU-RRH|SMARTAI|MOH|20261008103000||ORU^R01|MSG0001|P|2.5.1\nPID|1||P123||Okello^Ada"}
                value={sample}
                onChange={(event) => setSample(event.target.value)}
              />
            </label>
          </div>
        </Section>
      )}

      {tester.data && <Hl7TestResult result={tester.data} />}
      <ErrorNote error={tester.error ?? save.error} />

      <div className="flex flex-wrap justify-end gap-2">
        <a href={connection ? connectionHref(connection.id) : connectionsHref} className={buttonClass}>
          Cancel
        </a>
        {canTest && (
          <button type="button" className={buttonClass} onClick={runTest} disabled={tester.isPending}>
            {tester.isPending ? "Testing…" : "Test"}
          </button>
        )}
        <button type="submit" className={primaryButtonClass} disabled={save.isPending}>
          {save.isPending ? "Saving…" : connection ? "Save" : "Create HL7 v2 connection"}
        </button>
      </div>
    </form>
  );
}
