/** Connections (HTTP and DHIS2) of the caller's organisation, with their schedule and last run. */
import {
  CONNECTION_TYPE_LABELS,
  DHIS2_STREAMS,
  useConnectionAction,
  useConnections,
  useConnectionsMe,
  type Connection,
} from "../../connections";
import { buttonClass, primaryButtonClass } from "../../forms/context";
import { connectionEditHref, connectionHref } from "../router";
import { Card, EmptyState, ErrorNote, Icon, ICON, Loading, PageHeader, StateBadge, TimeAgo } from "../workspace/ui";

export const hostOf = (url: string) => {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
};

export const intervalLabel = (minutes: number) =>
  minutes % 1440 === 0
    ? `every ${minutes / 1440 === 1 ? "day" : `${minutes / 1440} days`}`
    : minutes % 60 === 0
      ? `every ${minutes / 60 === 1 ? "hour" : `${minutes / 60} hours`}`
      : `every ${minutes} min`;

/** "data every 15 min · metadata every 6 hours" — the enabled streams of a DHIS2 connection. */
export const scheduleLabel = (connection: Connection) =>
  connection.type === "dhis2"
    ? DHIS2_STREAMS.filter(({ stream }) => connection.spec.streams[stream] > 0)
        .map(({ stream }) => `${stream} ${intervalLabel(connection.spec.streams[stream])}`)
        .join(" · ") || "no stream scheduled"
    : connection.type === "hl7v2"
      ? "pushed by the sender"
      : intervalLabel(connection.interval_minutes);

/** What the connection reads from, in a few words. */
export const sourceLabel = (connection: Connection) =>
  connection.type === "dhis2"
    ? `${hostOf(connection.spec.url)} · ${connection.spec.source_id}`
    : connection.type === "hl7v2"
      ? `HL7 v2 from ${connection.spec.sending_application || "any"}@${connection.spec.sending_facility || "any"}`
      : connection.type === "fhir"
      ? `FHIR ${hostOf(connection.spec.url)} · ${connection.spec.resources.length} resource types`
      : `${connection.spec.request.method} ${hostOf(connection.spec.request.url)}`;

export function TypeBadge({ connection }: { connection: Connection }) {
  return (
    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-600">{CONNECTION_TYPE_LABELS[connection.type]}</span>
  );
}

function StartStop({ connection }: { connection: Connection }) {
  const action = useConnectionAction(connection.id);
  const active = connection.status === "active";
  return (
    <button
      type="button"
      className={buttonClass}
      disabled={action.isPending}
      onClick={() => action.mutate(active ? "stop" : "start")}
      title={active ? "Pause the schedule and cancel a running pull" : "Resume the schedule"}
    >
      {active ? "Stop" : "Start"}
    </button>
  );
}

export function ConnectionListPage() {
  const me = useConnectionsMe();
  const caps = me.data?.capabilities;
  const connections = useConnections(Boolean(caps?.view));

  if (me.isLoading) return <Loading />;
  if (!caps?.view) {
    return (
      <EmptyState title="You can't see connections">
        Ask an administrator for the <code>workflow:view</code> permission (or the <code>workflow-admin</code> role) in Casdoor.
      </EmptyState>
    );
  }
  return (
    <>
      <PageHeader
        title="Connections"
        description={`HTTP, DHIS2, FHIR and HL7 v2 sources streamed into ClickHouse and queried by forms${
          caps.manage_all_organizations ? " — every organisation's." : me.data?.organization ? ` for ${me.data.organization}.` : "."
        }`}
        actions={
          caps.create && (
            <>
              <a href={connectionEditHref(undefined, "hl7v2")} className={buttonClass}>
                <Icon d={ICON.plus} /> New HL7 v2 connection
              </a>
              <a href={connectionEditHref(undefined, "fhir")} className={buttonClass}>
                <Icon d={ICON.plus} /> New FHIR connection
              </a>
              <a href={connectionEditHref(undefined, "dhis2")} className={buttonClass}>
                <Icon d={ICON.plus} /> New DHIS2 connection
              </a>
              <a href={connectionEditHref()} className={primaryButtonClass}>
                <Icon d={ICON.plus} /> New HTTP connection
              </a>
            </>
          )
        }
      />
      {connections.isLoading && <Loading />}
      <ErrorNote error={connections.error} />
      {connections.data && connections.data.length === 0 && (
        <EmptyState
          title="No connections yet"
          action={
            caps.create && (
              <span className="flex flex-wrap justify-center gap-2">
                <a href={connectionEditHref(undefined, "hl7v2")} className={buttonClass}>Create an HL7 v2 connection</a>
                <a href={connectionEditHref(undefined, "fhir")} className={buttonClass}>Create a FHIR connection</a>
                <a href={connectionEditHref(undefined, "dhis2")} className={buttonClass}>Create a DHIS2 connection</a>
                <a href={connectionEditHref()} className={primaryButtonClass}>Create an HTTP connection</a>
              </span>
            )
          }
        >
          Point a connection at a DHIS2 server, a FHIR server or any JSON API, or receive HL7 v2 messages,, choose how often to pull it, and its records land in ClickHouse.
        </EmptyState>
      )}
      {connections.data && connections.data.length > 0 && (
        <Card className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-100 text-sm">
            <thead className="bg-slate-50 text-left text-xs text-slate-500">
              <tr>
                <th className="px-5 py-2.5 font-medium">Connection</th>
                <th className="px-3 py-2.5 font-medium">Status</th>
                <th className="hidden px-3 py-2.5 font-medium md:table-cell">Schedule</th>
                <th className="hidden px-3 py-2.5 font-medium sm:table-cell">Last run</th>
                <th className="hidden px-3 py-2.5 text-right font-medium lg:table-cell">Records</th>
                <th className="px-5 py-2.5" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {connections.data.map((connection) => (
                <tr key={connection.id} className="hover:bg-slate-50">
                  <td className="px-5 py-3">
                    <a href={connectionHref(connection.id)} className="font-medium text-slate-900 hover:text-indigo-700">
                      {connection.name}
                    </a>
                    <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
                      <TypeBadge connection={connection} />
                      {sourceLabel(connection)}
                      {caps.manage_all_organizations && connection.organization && <span> · {connection.organization}</span>}
                    </div>
                  </td>
                  <td className="px-3 py-3">
                    <StateBadge state={connection.status === "active" ? "active" : "stopped"} />
                  </td>
                  <td className="hidden px-3 py-3 text-slate-600 md:table-cell">{scheduleLabel(connection)}</td>
                  <td className="hidden px-3 py-3 sm:table-cell">
                    {connection.last_run_at ? (
                      <span className="flex items-center gap-2 text-slate-600">
                        {connection.last_status && <StateBadge state={connection.last_status} />}
                        <TimeAgo value={connection.last_run_at} />
                      </span>
                    ) : (
                      <span className="text-slate-400">Never</span>
                    )}
                  </td>
                  <td className="hidden px-3 py-3 text-right text-slate-600 tabular-nums lg:table-cell">
                    {connection.last_records ?? "—"}
                  </td>
                  <td className="px-5 py-3 text-right">{caps.run && <StartStop connection={connection} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </>
  );
}
