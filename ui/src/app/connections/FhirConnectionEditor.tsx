/**
 * Create or edit a FHIR connection: the server and how to sign in (none, basic,
 * bearer token, or OAuth2 client credentials — SMART Backend Services), what it is
 * for, which resource types to read (as FHIR searches), the ValueSets form fields
 * can pick codes from, the schedule and tuning. "Test" reads the server's
 * CapabilityStatement and the first page of the first resource type.
 */
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm, type UseFormReturn } from "react-hook-form";
import {
  fhirDefaultValues,
  fhirFormSchema,
  fromFhirConnection,
  toFhirCreate,
  toFhirSpec,
  toFhirUpdate,
  useSaveConnection,
  useTestConnection,
  type ConnectionTestResult,
  type FhirConnection,
  type FhirFormOutput,
  type FhirFormValues,
} from "../../connections";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { connectionHref, connectionsHref, navigate } from "../router";
import { ErrorNote } from "../workspace/ui";
import { Field, Section, UsageFields, wide } from "./formParts";

type Form = UseFormReturn<FhirFormValues, unknown, FhirFormOutput>;

function FhirTestResult({ result }: { result: ConnectionTestResult }) {
  if (!result.ok) {
    return (
      <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
        Test failed: {result.error}
      </p>
    );
  }
  const [summary = {}, ...resources] = result.sample as Record<string, unknown>[];
  const unsupported = (summary.unsupported as string[] | undefined) ?? [];
  return (
    <div className="space-y-2 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900" role="status">
      <p>
        Connected to FHIR {String(summary.fhirVersion ?? "")} ({String(summary.software || "unknown server")}) — {result.records} resource
        {result.records === 1 ? "" : "s"} on the first page of <span className="font-mono text-xs">{result.url}</span>.
      </p>
      {unsupported.length > 0 && (
        <p className="text-amber-800">The server does not list: {unsupported.join(", ")}.</p>
      )}
      {resources.length > 0 && (
        <pre className="max-h-64 overflow-auto rounded bg-white p-3 text-xs text-slate-800">{JSON.stringify(resources, null, 2)}</pre>
      )}
    </div>
  );
}

export function FhirEditor({ connection, canTest }: { connection?: FhirConnection; canTest: boolean }) {
  const form: Form = useForm<FhirFormValues, unknown, FhirFormOutput>({
    resolver: zodResolver(fhirFormSchema),
    defaultValues: connection ? fromFhirConnection(connection) : fhirDefaultValues(),
  });
  const save = useSaveConnection(connection?.id);
  const tester = useTestConnection(connection?.id);
  const register = form.register;
  const usage = form.watch("usage");
  const auth = form.watch("auth_type");

  const onSubmit = form.handleSubmit((values) => {
    save.mutate(connection ? toFhirUpdate(values, connection.spec) : toFhirCreate(values), {
      onSuccess: (saved) => navigate(connectionHref(saved.id)),
    });
  });

  const runTest = async () => {
    if (!(await form.trigger())) return;
    const values = fhirFormSchema.parse(form.getValues());
    tester.mutate({ type: "fhir", spec: toFhirSpec(values, connection?.spec), secret: values.secret || undefined });
  };

  const secretLabel = { none: "", basic: "Password", bearer: "Token", client_credentials: "Client secret" }[auth];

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
        {usage !== "forms" && (
          <Field form={form} name="interval_minutes" label="Pull every (minutes)" hint="60 = hourly. Runs never overlap.">
            <input type="number" min={1} className={inputClass} {...register("interval_minutes")} />
          </Field>
        )}
        {!connection && usage !== "forms" && (
          <label className="flex items-center gap-2 self-end pb-2 text-sm text-slate-700">
            <input type="checkbox" {...register("active")} /> Start the schedule when saved
          </label>
        )}
      </Section>

      <Section title="FHIR server" description="A FHIR R4 REST API. Secrets are stored encrypted and never shown again.">
        <div className={wide}>
          <Field form={form} name="url" label="Base URL" hint="Where /metadata and /Patient live.">
            <input className={inputClass} placeholder="https://hapi.example.org/fhir" {...register("url")} />
          </Field>
        </div>
        <Field form={form} name="auth_type" label="Authentication">
          <select className={inputClass} {...register("auth_type")}>
            <option value="none">None</option>
            <option value="basic">Username and password</option>
            <option value="bearer">Bearer token</option>
            <option value="client_credentials">OAuth2 client credentials (SMART Backend Services)</option>
          </select>
        </Field>
        {auth === "basic" && (
          <Field form={form} name="username" label="Username">
            <input className={inputClass} autoComplete="off" {...register("username")} />
          </Field>
        )}
        {auth === "client_credentials" && (
          <>
            <Field form={form} name="token_url" label="Token URL">
              <input className={inputClass} placeholder="https://auth.example.org/oauth2/token" {...register("token_url")} />
            </Field>
            <Field form={form} name="client_id" label="Client id">
              <input className={inputClass} autoComplete="off" {...register("client_id")} />
            </Field>
            <Field form={form} name="scope" label="Scope">
              <input className={inputClass} {...register("scope")} />
            </Field>
          </>
        )}
        {auth !== "none" && (
          <Field form={form} name="secret" label={secretLabel} hint={connection?.has_secret ? "Leave empty to keep the stored one." : undefined}>
            <input type="password" autoComplete="new-password" className={inputClass} {...register("secret")} />
          </Field>
        )}
        <label className="flex items-center gap-2 self-end pb-2 text-sm text-slate-700">
          <input type="checkbox" {...register("verify_tls")} /> Verify TLS certificates
        </label>
      </Section>

      <Section
        title="What to read"
        description="Organization, Location, Practitioner and other administrative resources become lookup lists (connection_metadata); clinical ones are data (connection_data)."
      >
        <div className={wide}>
          <Field
            form={form}
            name="resources"
            label="Resource types"
            hint="One FHIR search per line: Observation?category=vital-signs. Prefix metadata: or data: to choose the table."
          >
            <textarea rows={7} className={`${inputClass} font-mono`} {...register("resources")} />
          </Field>
        </div>
        <div className={wide}>
          <Field form={form} name="value_sets" label="ValueSets for coded form fields" hint="Canonical URLs, one per line; looked up live with $expand.">
            <textarea rows={2} className={`${inputClass} font-mono`} placeholder="http://hl7.org/fhir/ValueSet/condition-code" {...register("value_sets")} />
          </Field>
        </div>
        <Field form={form} name="initial_since" label="First run from" hint="Empty: everything the server has.">
          <input className={inputClass} placeholder="2025-01-01" {...register("initial_since")} />
        </Field>
        <Field form={form} name="overlap_seconds" label="Overlap (seconds)" hint="Re-read a little behind the last run.">
          <input type="number" min={0} className={inputClass} {...register("overlap_seconds")} />
        </Field>
      </Section>

      <Section title="Advanced">
        <Field form={form} name="page_size" label="Page size (_count)">
          <input type="number" min={1} className={inputClass} {...register("page_size")} />
        </Field>
        <Field form={form} name="max_pages" label="Max pages per resource and run">
          <input type="number" min={1} className={inputClass} {...register("max_pages")} />
        </Field>
        <Field form={form} name="timeout" label="Timeout (seconds)">
          <input type="number" min={1} className={inputClass} {...register("timeout")} />
        </Field>
        <Field form={form} name="attempts" label="Attempts per request">
          <input type="number" min={1} max={10} className={inputClass} {...register("attempts")} />
        </Field>
        <Field form={form} name="max_run_attempts" label="Attempts per run">
          <input type="number" min={1} max={20} className={inputClass} {...register("max_run_attempts")} />
        </Field>
      </Section>

      {tester.data && <FhirTestResult result={tester.data} />}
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
          {save.isPending ? "Saving…" : connection ? "Save" : "Create FHIR connection"}
        </button>
      </div>
    </form>
  );
}
