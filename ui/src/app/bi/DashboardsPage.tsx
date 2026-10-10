/**
 * Dashboards: the Superset dashboards the caller may see, one at a time.
 * Up to TAB_LIMIT they are tabs, beyond that a drop-down. Who sees what is the
 * API's business (Casdoor grants on `dashboards:<slug>`); this page shows what it gets.
 */
import { useBiMe, useDashboards, useOpenSuperset, type Dashboard } from "../../bi";
import { buttonClass, primaryButtonClass } from "../../forms/context";
import { biSetupHref, dashboardHref, navigate } from "../router";
import { EmptyState, ErrorNote, Icon, ICON, Loading, PageHeader } from "../workspace/ui";
import { EmbeddedDashboard } from "./EmbeddedDashboard";

export const TAB_LIMIT = 6;

function Picker({ dashboards, current }: { dashboards: Dashboard[]; current: Dashboard }) {
  if (dashboards.length <= 1) return null;
  if (dashboards.length > TAB_LIMIT) {
    return (
      <label className="mb-4 flex items-center gap-2 text-sm text-slate-600">
        Dashboard
        <select
          value={current.slug}
          onChange={(event) => navigate(dashboardHref(event.target.value))}
          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
        >
          {dashboards.map((dashboard) => (
            <option key={dashboard.slug} value={dashboard.slug}>
              {dashboard.title}
            </option>
          ))}
        </select>
      </label>
    );
  }
  return (
    <nav aria-label="Dashboards" role="tablist" className="-mx-1 mb-4 flex gap-1 overflow-x-auto border-b border-slate-200 px-1">
      {dashboards.map((dashboard) => {
        const active = dashboard.slug === current.slug;
        return (
          <a
            key={dashboard.slug}
            href={dashboardHref(dashboard.slug)}
            role="tab"
            aria-selected={active}
            className={`-mb-px shrink-0 border-b-2 px-3 py-2.5 text-sm font-medium transition ${
              active ? "border-indigo-600 text-indigo-700" : "border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-800"
            }`}
          >
            {dashboard.title}
          </a>
        );
      })}
    </nav>
  );
}

export function DashboardsPage({ slug }: { slug?: string }) {
  const me = useBiMe();
  const dashboards = useDashboards();
  const open = useOpenSuperset();
  const caps = me.data?.capabilities;
  const list = dashboards.data ?? [];
  const current = list.find((dashboard) => dashboard.slug === slug) ?? list[0];

  const actions = (
    <>
      {current?.can_edit && (
        <button type="button" className={buttonClass} disabled={open.isPending} onClick={() => open.mutate({ body: { dashboard: current.slug } })}>
          <Icon d={ICON.design} className="size-4" /> Edit in Superset
        </button>
      )}
      {caps?.design && (
        <a href={biSetupHref()} className={primaryButtonClass}>
          <Icon d={ICON.settings} className="size-4" /> BI setup
        </a>
      )}
    </>
  );

  return (
    <div>
      <PageHeader title={current?.title ?? "Dashboards"} eyebrow="Dashboards" actions={actions} />
      <ErrorNote error={open.error} />
      {dashboards.isLoading || me.isLoading ? (
        <Loading />
      ) : dashboards.error ? (
        <ErrorNote error={dashboards.error} />
      ) : !current ? (
        <EmptyState title="No dashboards yet" action={caps?.design ? <a href={biSetupHref()} className={primaryButtonClass}>Set up dashboards</a> : undefined}>
          {caps?.design ? "Sync the dashboards from Superset to show them here." : "No dashboard has been shared with you."}
        </EmptyState>
      ) : (
        <>
          <Picker dashboards={list} current={current} />
          <EmbeddedDashboard key={current.slug} slug={current.slug} title={current.title} />
        </>
      )}
    </div>
  );
}
