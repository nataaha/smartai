/**
 * BI setup: open Superset (signed in as the caller, no second login), sync its
 * dashboards into the app and choose which show, in what order.
 *
 * Superset's own /login sends the browser here with `?open=1&next=…`: the page
 * then signs the user in to Superset straight away and goes back.
 */
import { useEffect, useRef } from "react";
import { useBiMe, useDashboards, useOpenSuperset, useRemoveDashboard, useSyncDashboards, useUpdateDashboard, type Dashboard } from "../../bi";
import { buttonClass, primaryButtonClass } from "../../forms/context";
import { dashboardHref } from "../router";
import { Card, EmptyState, ErrorNote, Icon, ICON, Loading, PageHeader } from "../workspace/ui";

function OpeningSuperset({ next }: { next?: string }) {
  const me = useBiMe();
  const open = useOpenSuperset();
  const started = useRef(false);
  const allowed = me.data?.capabilities.superset;
  useEffect(() => {
    if (!allowed || started.current) return;
    started.current = true;
    open.mutate({ body: { next }, sameTab: true });
  }, [allowed, next, open]);

  if (me.isLoading) return <Loading label="Opening Superset…" />;
  if (!allowed) {
    return (
      <EmptyState title="Superset is not available to you">
        Ask an administrator for BI setup access (dashboards:design), or for edit access to a dashboard.
      </EmptyState>
    );
  }
  return open.error ? <ErrorNote error={open.error} /> : <Loading label="Opening Superset…" />;
}

function DashboardRow({ dashboard, index, count, manage, onMove }: { dashboard: Dashboard; index: number; count: number; manage: boolean; onMove: (delta: number) => void }) {
  const update = useUpdateDashboard();
  const remove = useRemoveDashboard();
  const busy = update.isPending || remove.isPending;
  return (
    <tr className="hover:bg-slate-50">
      <td className="px-5 py-3">
        <a href={dashboardHref(dashboard.slug)} className="font-medium text-slate-900 hover:text-indigo-700">
          {dashboard.title}
        </a>
        <div className="text-xs text-slate-500">
          <code>dashboards:{dashboard.slug}</code>
          {dashboard.organization ? "" : " · shared with every organisation"}
        </div>
        <ErrorNote error={update.error ?? remove.error} />
      </td>
      <td className="px-3 py-3 text-sm">
        {dashboard.active ? <span className="text-emerald-700">Shown</span> : <span className="text-slate-400">Hidden</span>}
      </td>
      <td className="hidden px-3 py-3 text-sm text-slate-500 sm:table-cell">{dashboard.superset_id ?? "—"}</td>
      <td className="px-5 py-3 text-right whitespace-nowrap">
        {manage && (
          <span className="inline-flex gap-1">
            <button type="button" className={buttonClass} disabled={busy || index === 0} onClick={() => onMove(-1)} aria-label={`Move ${dashboard.title} up`}>
              ↑
            </button>
            <button type="button" className={buttonClass} disabled={busy || index === count - 1} onClick={() => onMove(1)} aria-label={`Move ${dashboard.title} down`}>
              ↓
            </button>
            <button type="button" className={buttonClass} disabled={busy} onClick={() => update.mutate({ id: dashboard.id, body: { active: !dashboard.active } })}>
              {dashboard.active ? "Hide" : "Show"}
            </button>
            <button
              type="button"
              className={buttonClass}
              disabled={busy}
              aria-label={`Remove ${dashboard.title}`}
              onClick={() => {
                if (window.confirm(`Remove “${dashboard.title}” from the app? It stays in Superset.`)) remove.mutate(dashboard.id);
              }}
            >
              <Icon d={ICON.trash} className="size-4" />
            </button>
          </span>
        )}
      </td>
    </tr>
  );
}

function Registry() {
  const me = useBiMe();
  const caps = me.data?.capabilities;
  const dashboards = useDashboards(true, Boolean(caps?.design));
  const sync = useSyncDashboards();
  const update = useUpdateDashboard();
  const open = useOpenSuperset();
  const list = dashboards.data ?? [];

  const move = (index: number, delta: number) => {
    const reordered = [...list];
    const [item] = reordered.splice(index, 1);
    reordered.splice(index + delta, 0, item);
    reordered.forEach((dashboard, position) => {
      if (dashboard.position !== position) update.mutate({ id: dashboard.id, body: { position } });
    });
  };

  return (
    <>
      <PageHeader
        title="BI setup"
        eyebrow="Dashboards"
        description="Build dashboards in Superset, then sync them here. Each one gets viewer, editor and manager roles in Users & access; people see the dashboards their roles and groups allow."
        actions={
          <>
            {caps?.superset && (
              <button type="button" className={buttonClass} disabled={open.isPending} onClick={() => open.mutate({})}>
                <Icon d={ICON.sparkle} className="size-4" /> Open Superset
              </button>
            )}
            {caps?.design && (
              <button type="button" className={primaryButtonClass} disabled={sync.isPending} onClick={() => sync.mutate()}>
                {sync.isPending ? "Syncing…" : "Sync from Superset"}
              </button>
            )}
          </>
        }
      />
      <div className="space-y-3">
        <ErrorNote error={open.error ?? sync.error} />
        {sync.data && (
          <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
            {sync.data.added} added, {sync.data.updated} updated{sync.data.deactivated ? `, ${sync.data.deactivated} hidden (gone from Superset)` : ""}.
          </p>
        )}
        {me.isLoading || dashboards.isLoading ? (
          <Loading />
        ) : !caps?.design ? (
          <EmptyState title="Superset">Open Superset to edit the dashboards you have been given.</EmptyState>
        ) : dashboards.error ? (
          <ErrorNote error={dashboards.error} />
        ) : list.length === 0 ? (
          <EmptyState title="No dashboards yet">Create a dashboard in Superset, then sync.</EmptyState>
        ) : (
          <Card className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-100 text-sm">
              <thead className="bg-slate-50 text-left text-xs text-slate-500">
                <tr>
                  <th className="px-5 py-2.5 font-medium">Dashboard</th>
                  <th className="px-3 py-2.5 font-medium">In the app</th>
                  <th className="hidden px-3 py-2.5 font-medium sm:table-cell">Superset id</th>
                  <th className="px-5 py-2.5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {list.map((dashboard, index) => (
                  <DashboardRow key={dashboard.id} dashboard={dashboard} index={index} count={list.length} manage={Boolean(caps.manage)} onMove={(delta) => move(index, delta)} />
                ))}
              </tbody>
            </table>
          </Card>
        )}
      </div>
    </>
  );
}

export function BiSetupPage({ open, next, error }: { open?: boolean; next?: string; error?: string }) {
  return (
    <div>
      {error === "sso" && (
        <div className="mb-4">
          <ErrorNote error="Superset could not sign you in. The link may have expired — try again." />
        </div>
      )}
      {open ? <OpeningSuperset next={next} /> : <Registry />}
    </div>
  );
}
