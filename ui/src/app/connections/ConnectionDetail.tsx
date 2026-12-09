/** One connection (HTTP or DHIS2): what it is for, what it pulls, its schedule, actions and run history. */
import { useState, type FormEvent, type ReactNode } from "react";
import {
  CONNECTION_TYPE_LABELS,
  DHIS2_STREAMS,
  tableOf,
  useConnection,
  useConnectionAction,
  useConnectionRuns,
  useConnectionsMe,
  type Connection,
  type ConnectionAction,
  type Dhis2Connection,
  type Dhis2Stream,
  type FhirConnection,
  type Hl7Connection,
  type Hl7Endpoint,
  type HttpConnection,
} from "../../connections";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { connectionEditHref, connectionsHref, navigate } from "../router";
import { Card, EmptyState, ErrorNote, Loading, PageHeader, StateBadge, TimeAgo } from "../workspace/ui";
import { intervalLabel } from "./ConnectionList";

const AUTH_LABELS = { none: "None", bearer: "Bearer token", basic: "Username / password", api_key: "API key" } as const;
const PAGINATION_LABELS = {
  none: "Single request",
  page: "Page number",
  offset: "Offset / limit",
  cursor: "Cursor",
  next_link: "Next link",
} as const;

const USAGE_LABELS = { pull: "Pulling data", forms: "Form lookups only", both: "Pulling data and form lookups" } as const;

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium text-slate-500">{label}</dt>
      <dd className="mt-0.5 text-sm break-words text-slate-900">{children}</dd>
    </div>
  );
}

function Usage({ connection }: { connection: Connection }) {
  return (
    <>
      <Fact label="Used for">{USAGE_LABELS[connection.usage ?? "pull"]}</Fact>
      <Fact label="Offers">
        {connection.capabilities?.length ? connection.capabilities.join(", ").replace(/_/g, " ") : "—"}
        {connection.source_id && (
          <div className="font-mono text-xs text-slate-500">source_id {connection.source_id}</div>
        )}
      </Fact>
    </>
  );
}

function Summary({ connection }: { connection: HttpConnection }) {
  const { spec } = connection;
  return (
    <Card className="p-5">
      <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label="Type">{CONNECTION_TYPE_LABELS.http}</Fact>
        <Fact label="Request">
          <span className="font-mono text-xs">
            {spec.request.method} {spec.request.url}
          </span>
        </Fact>
        <Fact label="Authentication">
          {AUTH_LABELS[spec.auth.type]}
          {spec.auth.type !== "none" && !connection.has_secret && <span className="text-amber-700"> · no secret stored</span>}
        </Fact>
        <Fact label="Schedule">
          {intervalLabel(connection.interval_minutes)} · <StateBadge state={connection.status} />
        </Fact>
        <Fact label="Records">{spec.response.records_path ? <code>{spec.response.records_path}</code> : "The whole response"}</Fact>
        <Fact label="Pagination">{PAGINATION_LABELS[spec.pagination.type]}</Fact>
        <Fact label="Incremental">
          {spec.incremental.mode === "none"
            ? "Full read every run"
            : spec.incremental.mode === "fetch_time"
              ? "Since the last run"
              : `Newest ${spec.incremental.field}`}
          {connection.watermark && <div className="font-mono text-xs text-slate-500">from {connection.watermark}</div>}
        </Fact>
        <Fact label="ClickHouse">
          <code>{spec.target?.table === "metadata" ? "connection_metadata" : "connection_data"}</code> ·{" "}
          {spec.target?.resource ?? "records"}
          {spec.mapping && (
            <>
              {" "}· view <code>{spec.mapping.table}</code> ({spec.mapping.columns.length} columns)
            </>
          )}
        </Fact>
        <Usage connection={connection} />
        <Fact label="Retries">
          {spec.retry.attempts} per request · {spec.retry.max_run_attempts} per run
        </Fact>
        {connection.organization && <Fact label="Organisation">{connection.organization}</Fact>}
      </dl>
    </Card>
  );
}

const idList = (ids: string[], empty: string) => (ids.length ? <span className="font-mono text-xs">{ids.join(", ")}</span> : empty);

function Dhis2Summary({ connection }: { connection: Dhis2Connection }) {
  const { spec } = connection;
  return (
    <Card className="p-5">
      <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label="Type">{CONNECTION_TYPE_LABELS.dhis2}</Fact>
        <Fact label="Server">
          <span className="font-mono text-xs">{spec.url}</span>
        </Fact>
        <Fact label="Signs in as">
          {spec.username}
          {!connection.has_secret && <span className="text-amber-700"> · no password stored</span>}
        </Fact>
        <Fact label="Source id">
          <code>{spec.source_id}</code>
        </Fact>
        <Fact label="Data sets">{idList(spec.data_sets, "Every data set the user can see")}</Fact>
        <Fact label="Programs">{idList(spec.programs, "Every program the user can see")}</Fact>
        <Fact label="Org units">{idList(spec.org_units, "The user's assigned org units")}</Fact>
        <Fact label="ClickHouse">
          <code>connection_data</code> + <code>connection_metadata</code> (views <code>dhis2_*</code>)
        </Fact>
        <Usage connection={connection} />
        <Fact label="Status">
          <StateBadge state={connection.status} />
        </Fact>
        {connection.organization && <Fact label="Organisation">{connection.organization}</Fact>}
      </dl>
    </Card>
  );
}

const FHIR_AUTH_LABELS = {
  none: "None",
  basic: "Username / password",
  bearer: "Bearer token",
  client_credentials: "OAuth2 client credentials",
} as const;

function FhirSummary({ connection }: { connection: FhirConnection }) {
  const { spec } = connection;
  const byTable = (table: "data" | "metadata") =>
    spec.resources.filter((resource) => tableOf(resource) === table).map((resource) => resource.type);
  return (
    <Card className="p-5">
      <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label="Type">{CONNECTION_TYPE_LABELS.fhir}</Fact>
        <Fact label="Server">
          <span className="font-mono text-xs">{spec.url}</span>
        </Fact>
        <Fact label="Authentication">
          {FHIR_AUTH_LABELS[spec.auth.type]}
          {spec.auth.type !== "none" && !connection.has_secret && <span className="text-amber-700"> · no secret stored</span>}
        </Fact>
        <Fact label="Schedule">
          {connection.usage === "forms" ? "Not pulled" : intervalLabel(connection.interval_minutes)} ·{" "}
          <StateBadge state={connection.status} />
          {connection.watermark && <div className="font-mono text-xs text-slate-500">from {connection.watermark}</div>}
        </Fact>
        <Fact label="Data (connection_data)">{idList(byTable("data"), "—")}</Fact>
        <Fact label="Lookup lists (connection_metadata)">{idList(byTable("metadata"), "—")}</Fact>
        {spec.value_sets.length > 0 && <Fact label="ValueSets">{idList(spec.value_sets, "—")}</Fact>}
        <Fact label="ClickHouse views">
          <code>fhir_patients</code>, <code>fhir_encounters</code>, <code>fhir_observations</code>, …
        </Fact>
        <Usage connection={connection} />
        {connection.organization && <Fact label="Organisation">{connection.organization}</Fact>}
      </dl>
    </Card>
  );
}

function Hl7Summary({ connection, listener }: { connection: Hl7Connection; listener?: string | null }) {
  const { spec } = connection;
  return (
    <Card className="p-5">
      <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label="Type">{CONNECTION_TYPE_LABELS.hl7v2}</Fact>
        <Fact label="Sender">
          <span className="font-mono text-xs">
            {spec.sending_application || "any application"} @ {spec.sending_facility || "any facility"}
          </span>
        </Fact>
        <Fact label="Sends to">{listener ? <code>{listener}</code> : "The MLLP listener (hl7.port, default 2575)"}</Fact>
        <Fact label="Accepts">{spec.message_types.length ? idList(spec.message_types, "") : "Every message type"}</Fact>
        <Fact label="From">{spec.allowed_peers.length ? idList(spec.allowed_peers, "") : "Any address"}</Fact>
        <Fact label="Last message">
          {connection.last_run_at ? <TimeAgo value={connection.last_run_at} /> : "None yet"} ·{" "}
          <StateBadge state={connection.status} />
        </Fact>
        <Fact label="ClickHouse views">
          <code>hl7_messages</code>, <code>hl7_observations</code>, <code>hl7_patients</code>
        </Fact>
        <Usage connection={connection} />
        {connection.organization && <Fact label="Organisation">{connection.organization}</Fact>}
      </dl>
    </Card>
  );
}

function CopyValue({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <span className="inline-flex items-center gap-2">
      <code className="font-mono text-xs">{value}</code>
      {typeof navigator !== "undefined" && navigator.clipboard && (
        <button
          type="button"
          className="text-xs text-indigo-600 hover:underline"
          onClick={() => {
            void navigator.clipboard.writeText(value).then(() => {
              setCopied(true);
              window.setTimeout(() => setCopied(false), 1500);
            });
          }}
        >
          {copied ? "Copied" : "Copy"}
        </button>
      )}
    </span>
  );
}

function bytesLabel(bytes: number) {
  return bytes >= 1024 * 1024 ? `${Math.round(bytes / (1024 * 1024))} MB` : `${Math.round(bytes / 1024)} KB`;
}

/** What to enter in the sending device or system (its HL7 / LIS / interface-engine settings). */
function Hl7DeviceSetup({ connection, endpoint }: { connection: Hl7Connection; endpoint?: Hl7Endpoint | null }) {
  const { spec } = connection;
  // Without hl7.public_address the server does not know its public name: show the one the app is served from.
  const fallbackHost = typeof window !== "undefined" ? window.location.hostname : "";
  const host = endpoint?.domain || endpoint?.ip_addresses[0] || fallbackHost;
  const configured = Boolean(endpoint?.domain || endpoint?.ip_addresses.length);
  const port = endpoint?.port ?? 2575;
  return (
    <section>
      <h2 className="mb-1 text-sm font-semibold text-slate-900">Device setup</h2>
      <p className="mb-3 text-sm text-slate-600">
        Enter these in the sending device, LIS or interface engine (its HL7 / MLLP / “LIS host” settings).
      </p>
      <Card className="p-5">
        <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Fact label="Server (host / domain)">
            {host ? <CopyValue value={host} /> : "—"}
            {!configured && (
              <div className="mt-1 text-xs text-amber-700">
                This web app’s host name — the listener may be reachable under another. An administrator sets it with{" "}
                <code>hl7.public_address</code>.
              </div>
            )}
          </Fact>
          <Fact label="IP address">
            {endpoint?.ip_addresses.length ? (
              <span className="flex flex-col gap-1">
                {endpoint.ip_addresses.map((ip) => (
                  <CopyValue key={ip} value={ip} />
                ))}
              </span>
            ) : (
              "Not known — use the host name, or ask an administrator"
            )}
          </Fact>
          <Fact label="Port">
            <CopyValue value={String(port)} />
          </Fact>
          <Fact label="TLS / SSL">
            {endpoint?.tls ? "Yes — enable TLS in the sender (no client certificate needed)" : "No — plain TCP (keep it on a private network or VPN)"}
          </Fact>
          <Fact label="Protocol">
            {endpoint?.transport ?? "TCP"}, {endpoint?.framing ?? "MLLP"}; the sender connects (client mode)
          </Fact>
          <Fact label="HL7 version">Any 2.x (2.3, 2.3.1, 2.4, 2.5, 2.5.1 …), ER7 pipe-delimited</Fact>
          <Fact label="Sending application (MSH-3)">
            {spec.sending_application ? <CopyValue value={spec.sending_application} /> : "Any value"}
          </Fact>
          <Fact label="Sending facility (MSH-4)">
            {spec.sending_facility ? <CopyValue value={spec.sending_facility} /> : "Any value"}
          </Fact>
          <Fact label="Receiving application / facility (MSH-5 / 6)">Any value — not checked</Fact>
          <Fact label="Message types">{spec.message_types.length ? idList(spec.message_types, "") : "Every type"}</Fact>
          <Fact label="Must connect from">{spec.allowed_peers.length ? idList(spec.allowed_peers, "") : "Any address"}</Fact>
          <Fact label="Acknowledgement">{endpoint?.acknowledgement ?? "Original mode: AA accepted, AE resend, AR rejected"}</Fact>
          <Fact label="Character set">{endpoint?.charset ?? "utf-8"} when MSH-18 is empty</Fact>
          <Fact label="Limits">
            {endpoint ? (
              <>
                {bytesLabel(endpoint.max_message_bytes)} per message; idle connections closed after{" "}
                {Math.round(endpoint.idle_timeout_seconds / 60)} min (keep-alive or reconnect)
              </>
            ) : (
              "—"
            )}
          </Fact>
          <Fact label="Status">
            <StateBadge state={connection.status} />
            {connection.status !== "active" && <div className="mt-1 text-xs text-slate-500">Start the connection to accept messages.</div>}
          </Fact>
        </dl>
      </Card>
    </section>
  );
}

function Streams({ connection, canRun, act }: { connection: Dhis2Connection; canRun: boolean; act: (action: ConnectionAction) => void }) {
  return (
    <Card className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-100 text-sm">
        <thead className="bg-slate-50 text-left text-xs text-slate-500">
          <tr>
            <th className="px-5 py-2.5 font-medium">Stream</th>
            <th className="px-3 py-2.5 font-medium">Schedule</th>
            <th className="hidden px-3 py-2.5 font-medium sm:table-cell">Synced up to</th>
            <th className="px-5 py-2.5" />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {DHIS2_STREAMS.map(({ stream, label, hint }) => {
            const minutes = connection.spec.streams[stream];
            const watermark = connection.watermarks?.[stream];
            return (
              <tr key={stream}>
                <td className="px-5 py-3">
                  <div className="font-medium text-slate-900">{label}</div>
                  <div className="text-xs text-slate-500">{hint}</div>
                </td>
                <td className="px-3 py-3 text-slate-600">{minutes > 0 ? intervalLabel(minutes) : <span className="text-slate-400">Off</span>}</td>
                <td className="hidden px-3 py-3 font-mono text-xs text-slate-600 sm:table-cell">
                  {watermark ?? <span className="font-sans text-slate-400">Not synced yet</span>}
                </td>
                <td className="px-5 py-3 text-right">
                  {canRun && (
                    <button type="button" className={buttonClass} onClick={() => act({ run: stream })} aria-label={`Run ${label} now`}>
                      Run now
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Card>
  );
}

function Backfill({ act, pending }: { act: (action: ConnectionAction) => void; pending: boolean }) {
  const [stream, setStream] = useState<Dhis2Stream>("data");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const needsRange = stream !== "metadata";

  const submit = (event: FormEvent) => {
    event.preventDefault();
    act({ backfill: { stream, start: needsRange ? start : null, end: needsRange ? end : null } });
  };

  return (
    <Card className="p-5">
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700">Stream</span>
          <select className={inputClass} value={stream} onChange={(event) => setStream(event.target.value as Dhis2Stream)}>
            {DHIS2_STREAMS.map(({ stream: value, label }) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {needsRange && (
          <>
            <label className="block">
              <span className="mb-1 block text-sm font-medium text-slate-700">From</span>
              <input type="date" required className={inputClass} value={start} onChange={(event) => setStart(event.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block text-sm font-medium text-slate-700">To</span>
              <input type="date" required min={start} className={inputClass} value={end} onChange={(event) => setEnd(event.target.value)} />
            </label>
          </>
        )}
        <button type="submit" className={buttonClass} disabled={pending}>
          Start backfill
        </button>
      </form>
      <p className="mt-2 text-xs text-slate-500">
        {needsRange
          ? "Reloads the periods in this range, month by month. The schedule's position is not changed."
          : "Reloads every metadata resource in full."}
      </p>
    </Card>
  );
}

function Runs({ connectionId }: { connectionId: string }) {
  const runs = useConnectionRuns(connectionId);
  const streams = runs.data?.some((run) => run.stream);
  if (runs.isLoading) return <Loading />;
  if (runs.error) return <ErrorNote error={runs.error} />;
  if (!runs.data?.length) return <EmptyState title="No runs yet">The first run starts on the schedule, or now with “Run now”.</EmptyState>;
  return (
    <Card className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-100 text-sm">
        <thead className="bg-slate-50 text-left text-xs text-slate-500">
          <tr>
            <th className="px-5 py-2.5 font-medium">Started</th>
            <th className="px-3 py-2.5 font-medium">Status</th>
            {streams && <th className="px-3 py-2.5 font-medium">Stream</th>}
            <th className="hidden px-3 py-2.5 font-medium sm:table-cell">Trigger</th>
            <th className="px-3 py-2.5 text-right font-medium">Records</th>
            {!streams && <th className="hidden px-3 py-2.5 text-right font-medium md:table-cell">Pages</th>}
            <th className="hidden px-5 py-2.5 font-medium lg:table-cell">Detail</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {runs.data.map((run) => (
            <tr key={run.id} className="align-top">
              <td className="px-5 py-3 text-slate-600">
                <TimeAgo value={run.started_at} />
              </td>
              <td className="px-3 py-3">
                <StateBadge state={run.status} />
              </td>
              {streams && <td className="px-3 py-3 text-slate-600 capitalize">{run.stream ?? "—"}</td>}
              <td className="hidden px-3 py-3 text-slate-600 capitalize sm:table-cell">{run.trigger}</td>
              <td className="px-3 py-3 text-right tabular-nums">{run.records}</td>
              {!streams && <td className="hidden px-3 py-3 text-right tabular-nums md:table-cell">{run.pages}</td>}
              <td className="hidden max-w-md px-5 py-3 text-xs lg:table-cell">
                {run.error ? <span className="text-red-700">{run.error}</span> : run.watermark && <span className="font-mono text-slate-500">→ {run.watermark}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

export function ConnectionDetailPage({ connectionId }: { connectionId: string }) {
  const me = useConnectionsMe();
  const caps = me.data?.capabilities;
  const connection = useConnection(caps?.view ? connectionId : undefined);
  const action = useConnectionAction(connectionId);
  const [notice, setNotice] = useState<string | null>(null);

  if (me.isLoading || connection.isLoading) return <Loading />;
  if (!caps?.view) return <EmptyState title="You can't see connections">This needs the workflow:view permission.</EmptyState>;
  if (connection.error) return <ErrorNote error={connection.error} />;
  const data = connection.data!;
  const active = data.status === "active";

  const act = (name: ConnectionAction) => {
    setNotice(null);
    action.mutate(name, {
      onSuccess: (result) => {
        if (name === "delete") return navigate(connectionsHref);
        if (name === "run" || (typeof name === "object" && "run" in name)) {
          return setNotice("Run started — it shows up below in a moment.");
        }
        if (typeof name === "object") return setNotice("Backfill started — it shows up below in a moment.");
        if (name === "reindex") return setNotice(`Search index rebuilt: ${(result as { documents: number }).documents} documents.`);
        const saved = result as Connection;
        const warning = saved.schedule_warning ?? saved.warehouse_warning;
        if (warning) setNotice(warning);
      },
    });
  };
  const dhis2 = data.type === "dhis2";
  const pulls = data.usage !== "forms";
  // HL7 v2 is pushed by the sender: Stop/Start accept or refuse messages; there is nothing to run.
  const pushed = data.type === "hl7v2";

  return (
    <>
      <PageHeader
        eyebrow={<a href={connectionsHref} className="hover:text-slate-700">Connections</a>}
        title={data.name}
        description={data.description}
        actions={
          <>
            {caps.run && data.search_index && (
              <button type="button" className={buttonClass} disabled={action.isPending} onClick={() => act("reindex")}>
                Rebuild search index
              </button>
            )}
            {caps.run && pulls && (
              <>
                {!dhis2 && !pushed && (
                  <button type="button" className={primaryButtonClass} disabled={action.isPending} onClick={() => act("run")}>
                    Run now
                  </button>
                )}
                <button type="button" className={buttonClass} disabled={action.isPending} onClick={() => act(active ? "stop" : "start")}>
                  {active ? "Stop" : "Start"}
                </button>
              </>
            )}
            {caps.update && (
              <a href={connectionEditHref(connectionId)} className={buttonClass}>
                Edit
              </a>
            )}
            {caps.delete && (
              <button
                type="button"
                className={`${buttonClass} text-red-700`}
                disabled={action.isPending}
                onClick={() => {
                  if (window.confirm(`Delete “${data.name}”, its schedule and run history? Data already in ClickHouse stays.`)) act("delete");
                }}
              >
                Delete
              </button>
            )}
          </>
        }
      />
      <div className="space-y-6">
        <ErrorNote error={action.error} />
        {notice && <p className="rounded-md border border-indigo-200 bg-indigo-50 px-4 py-3 text-sm text-indigo-800" role="status">{notice}</p>}
        {data.last_status === "failed" && data.last_error && (
          <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
            Last run failed: {data.last_error}
          </p>
        )}
        {data.type === "dhis2" ? (
          <>
            <Dhis2Summary connection={data} />
            <section>
              <h2 className="mb-3 text-sm font-semibold text-slate-900">Streams</h2>
              <Streams connection={data} canRun={Boolean(caps.run) && pulls} act={act} />
            </section>
            {caps.run && pulls && (
              <section>
                <h2 className="mb-3 text-sm font-semibold text-slate-900">Backfill</h2>
                <Backfill act={act} pending={action.isPending} />
              </section>
            )}
          </>
        ) : data.type === "hl7v2" ? (
          <>
            <Hl7Summary connection={data} listener={me.data?.hl7_listener} />
            <Hl7DeviceSetup connection={data} endpoint={me.data?.hl7_endpoint} />
          </>
        ) : data.type === "fhir" ? (
          <FhirSummary connection={data} />
        ) : (
          <Summary connection={data} />
        )}
        {!pushed && (
          <section>
            <h2 className="mb-3 text-sm font-semibold text-slate-900">Runs</h2>
            <Runs connectionId={connectionId} />
          </section>
        )}
      </div>
    </>
  );
}
