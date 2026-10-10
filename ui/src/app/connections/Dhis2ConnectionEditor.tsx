/**
 * Create or edit a DHIS2 connection: the server and the user it signs in as, what
 * to sync (data sets, programs, org units — empty: whatever the user can see), one
 * schedule per stream, and tuning. A new one comes preconfigured. "Test" signs in
 * with the values on screen without saving anything.
 */
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm, type UseFormReturn } from "react-hook-form";
import {
  dhis2DefaultValues,
  dhis2FormSchema,
  DHIS2_STREAMS,
  fromDhis2Connection,
  suggestSourceId,
  toDhis2Create,
  toDhis2Spec,
  toDhis2Update,
  useSaveConnection,
  useTestConnection,
  type ConnectionTestResult,
  type Dhis2Connection,
  type Dhis2FormOutput,
  type Dhis2FormValues,
} from "../../connections";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { connectionHref, connectionsHref, navigate } from "../router";
import { ErrorNote } from "../workspace/ui";
import { Field, Section, UsageFields, wide } from "./formParts";

type Form = UseFormReturn<Dhis2FormValues, unknown, Dhis2FormOutput>;

function Dhis2TestResult({ result }: { result: ConnectionTestResult }) {
  if (!result.ok) {
    return (
      <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
        Test failed: {result.error}
      </p>
    );
  }
  const [info = {}, user = {}] = result.sample as Record<string, unknown>[];
  return (
    <div className="space-y-1 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900" role="status">
      <p>
        Signed in to DHIS2 {String(info.version ?? "")} as <strong>{String(user.user ?? "")}</strong>.
      </p>
      <p className="text-xs">
        Server time {String(info.serverDate ?? "—")} · org units to sync:{" "}
        <span className="font-mono">{((user.organisationUnits as string[] | undefined) ?? []).join(", ") || "none"}</span>
      </p>
    </div>
  );
}

const idsHint = "Ids, comma- or line-separated. Empty: whatever the user can see.";

export function Dhis2Editor({ connection, canTest }: { connection?: Dhis2Connection; canTest: boolean }) {
  const form: Form = useForm<Dhis2FormValues, unknown, Dhis2FormOutput>({
    resolver: zodResolver(dhis2FormSchema),
    defaultValues: connection ? fromDhis2Connection(connection) : dhis2DefaultValues(),
  });
  const save = useSaveConnection(connection?.id);
  const tester = useTestConnection(connection?.id);
  const register = form.register;
  const usage = form.watch("usage");

  const onSubmit = form.handleSubmit((values) => {
    save.mutate(connection ? toDhis2Update(values) : toDhis2Create(values), {
      onSuccess: (saved) => navigate(connectionHref(saved.id)),
    });
  });

  const runTest = async () => {
    if (!(await form.trigger())) return;
    const values = dhis2FormSchema.parse(form.getValues());
    tester.mutate({ type: "dhis2", spec: toDhis2Spec(values), secret: values.password || undefined });
  };

  // A new connection's source id follows the server until it is typed in.
  const urlField = register("url", {
    onBlur: (event) => {
      if (!connection && !form.getValues("source_id")) form.setValue("source_id", suggestSourceId(event.target.value));
    },
  });

  return (
    <form onSubmit={onSubmit} className="space-y-6" noValidate>
      <Section title="Connection">
        <Field form={form} name="name" label="Name">
          <input className={inputClass} {...register("name")} />
        </Field>
        <Field form={form} name="description" label="Description">
          <input className={inputClass} {...register("description")} />
        </Field>
        <UsageFields form={form} register={register} indexable={usage !== "forms"} />
        {!connection && usage !== "forms" && (
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" {...register("active")} /> Start the schedules when saved
          </label>
        )}
      </Section>

      <Section title="DHIS2 server" description="The password is stored encrypted and never shown again.">
        <Field form={form} name="url" label="Server URL" hint="The DHIS2 root, without /api.">
          <input className={inputClass} placeholder="https://dhis2.example.org" {...urlField} />
        </Field>
        <Field form={form} name="source_id" label="Source id" hint="Tags every row in ClickHouse; unique per DHIS2 connection.">
          <input className={inputClass} placeholder="uganda" {...register("source_id")} />
        </Field>
        <Field form={form} name="username" label="Username">
          <input className={inputClass} autoComplete="off" {...register("username")} />
        </Field>
        <Field form={form} name="password" label="Password" hint={connection?.has_secret ? "Leave empty to keep the stored one." : undefined}>
          <input type="password" autoComplete="new-password" className={inputClass} {...register("password")} />
        </Field>
      </Section>

      <Section title="What to sync">
        <Field form={form} name="data_sets" label="Data sets" hint={idsHint}>
          <textarea rows={3} className={`${inputClass} font-mono`} {...register("data_sets")} />
        </Field>
        <Field form={form} name="programs" label="Programs" hint={idsHint}>
          <textarea rows={3} className={`${inputClass} font-mono`} {...register("programs")} />
        </Field>
        <Field form={form} name="org_units" label="Org units" hint="Roots, with their descendants. Empty: the user's assigned org units.">
          <textarea rows={3} className={`${inputClass} font-mono`} {...register("org_units")} />
        </Field>
        <Field form={form} name="metadata_resources" label="Metadata resources" hint="Synced for joining names onto the facts.">
          <textarea rows={3} className={`${inputClass} font-mono`} {...register("metadata_resources")} />
        </Field>
      </Section>

      <Section title="Schedule" description="Minutes between runs of each stream; 0 turns a stream off. Runs never overlap.">
        {DHIS2_STREAMS.map(({ stream, label, hint }) => (
          <Field key={stream} form={form} name={`streams.${stream}`} label={`${label} (minutes)`} hint={hint}>
            <input type="number" min={0} className={inputClass} {...register(`streams.${stream}`)} />
          </Field>
        ))}
        <Field form={form} name="initial_lookback_days" label="First sync looks back (days)" hint="Older history: a backfill from the connection's page.">
          <input type="number" min={0} className={inputClass} {...register("initial_lookback_days")} />
        </Field>
      </Section>

      <Section title="Advanced">
        <Field form={form} name="overlap_seconds" label="Overlap (seconds)" hint="Re-read a little behind the watermark.">
          <input type="number" min={0} className={inputClass} {...register("overlap_seconds")} />
        </Field>
        <Field form={form} name="page_size" label="Page size">
          <input type="number" min={1} className={inputClass} {...register("page_size")} />
        </Field>
        <Field form={form} name="timeout" label="Timeout (seconds)">
          <input type="number" min={1} className={inputClass} {...register("timeout")} />
        </Field>
        <Field form={form} name="max_connections" label="Parallel requests">
          <input type="number" min={1} max={50} className={inputClass} {...register("max_connections")} />
        </Field>
        <Field form={form} name="max_run_attempts" label="Attempts per run">
          <input type="number" min={1} max={20} className={inputClass} {...register("max_run_attempts")} />
        </Field>
        <label className={`${wide} flex items-center gap-2 text-sm text-slate-700`}>
          <input type="checkbox" {...register("tracker_legacy_params")} /> DHIS2 older than 2.41 (legacy tracker parameters)
        </label>
      </Section>

      {tester.data && <Dhis2TestResult result={tester.data} />}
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
          {save.isPending ? "Saving…" : connection ? "Save" : "Create DHIS2 connection"}
        </button>
      </div>
    </form>
  );
}
