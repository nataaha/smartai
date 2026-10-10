/** Overview, the forms catalogue, and one form's page (its submissions). */
import { useMemo, useState } from "react";
import { useForms, useInbox, useInstances, useMe, useMyInstances, useRuntime, type FormSummary } from "../../forms";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { builderHref, designHref, formDetailHref, formHref, formsHref, inboxHref, submissionsHref } from "../router";
import { InstanceRows } from "./WorkLists";
import { Card, EmptyState, ErrorNote, Icon, ICON, instanceTitle, Loading, PageHeader, StateBadge, TimeAgo } from "./ui";

const categoryLabel = (category?: string | null) =>
  category ? category.replace(/[-_]/g, " ").replace(/^\w/, (c) => c.toUpperCase()) : "General";

function Stat({ label, value, href, hint }: { label: string; value: number | string; href: string; hint: string }) {
  return (
    <a href={href} className="group rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-indigo-200 hover:shadow-md">
      <p className="text-sm text-slate-500">{label}</p>
      <p className="mt-1 text-3xl font-semibold tracking-tight text-slate-900">{value}</p>
      <p className="mt-2 text-xs text-slate-500 group-hover:text-indigo-600">{hint} →</p>
    </a>
  );
}

/** Sub-forms (lab results of a patient) are filled in from their parent, never on their own. */
const fillable = (form: FormSummary) => Boolean(form.canCreate) && form.standalone !== false;

function FormTile({ form }: { form: FormSummary }) {
  return (
    <li className="flex flex-col rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-indigo-200 hover:shadow-md">
      <div className="flex items-start justify-between gap-3">
        <a href={formDetailHref(form.id)} className="text-base font-semibold text-slate-900 hover:text-indigo-700">
          {form.name}
        </a>
        {!form.publishedVersion && <StateBadge state="draft" />}
      </div>
      {form.description && <p className="mt-1 line-clamp-2 text-sm text-slate-600">{form.description}</p>}
      <p className="mt-3 text-xs text-slate-500">
        {categoryLabel(form.category)}
        {form.organization === null && " · Shared"}
        {form.publishedVersion ? ` · v${form.publishedVersion}` : ""}
        {form.standalone === false && " · Filled in from another form"}
      </p>
      <div className="mt-4 flex flex-wrap gap-2 pt-1">
        {fillable(form) && (
          <a href={formHref(form.id)} className={primaryButtonClass}>
            Fill in
          </a>
        )}
        <a href={formDetailHref(form.id)} className={buttonClass}>
          {form.canReview ? "Submissions" : "Open"}
        </a>
      </div>
    </li>
  );
}

export function OverviewPage() {
  const me = useMe();
  const forms = useForms();
  const inbox = useInbox();
  const mine = useMyInstances({ limit: 5 });
  const canDesign = me.data?.capabilities.design ?? false;
  const startable = (forms.data ?? []).filter(fillable);
  const firstName = (me.data?.user.name ?? "").split(" ")[0];

  return (
    <>
      <PageHeader
        eyebrow={me.data?.user.organization ? `Organisation · ${me.data.user.organization}` : undefined}
        title={firstName ? `Welcome back, ${firstName}` : "Overview"}
        description="Your work across every form: what waits for you, what you have sent, and what you can start."
        actions={
          canDesign && (
            <a href={builderHref()} className={primaryButtonClass}>
              <Icon d={ICON.plus} /> New form
            </a>
          )
        }
      />
      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label="Waiting for you" value={inbox.data?.total ?? "–"} href={inboxHref} hint="Open inbox" />
        <Stat label="Your submissions" value={mine.data?.total ?? "–"} href={submissionsHref} hint="See all" />
        <Stat label="Forms you can fill in" value={forms.data ? startable.length : "–"} href={formsHref} hint="Browse forms" />
      </div>

      <div className="mt-8 grid gap-6 lg:grid-cols-2">
        <Card>
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
            <h2 className="text-sm font-semibold text-slate-900">Waiting for you</h2>
            <a href={inboxHref} className="text-xs font-medium text-indigo-600 hover:text-indigo-500">View all</a>
          </div>
          {inbox.data?.items.length ? (
            <InstanceRows items={inbox.data.items.slice(0, 5)} />
          ) : (
            <p className="px-5 py-6 text-sm text-slate-500">{inbox.isLoading ? "Loading…" : "Nothing needs your attention."}</p>
          )}
        </Card>
        <Card>
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
            <h2 className="text-sm font-semibold text-slate-900">Your recent submissions</h2>
            <a href={submissionsHref} className="text-xs font-medium text-indigo-600 hover:text-indigo-500">View all</a>
          </div>
          {mine.data?.items.length ? (
            <InstanceRows items={mine.data.items} showOwner={false} />
          ) : (
            <p className="px-5 py-6 text-sm text-slate-500">{mine.isLoading ? "Loading…" : "You haven't submitted anything yet."}</p>
          )}
        </Card>
      </div>

      <h2 className="mt-10 mb-3 text-sm font-semibold text-slate-900">Start a form</h2>
      <ErrorNote error={forms.error} />
      {forms.data && startable.length === 0 && (
        <EmptyState
          title="No forms to fill in yet"
          action={canDesign && <a href={builderHref()} className={primaryButtonClass}>Design the first form</a>}
        >
          {canDesign ? "Design a form and publish it to make it available to your organisation." : "Forms published for your organisation and role will appear here."}
        </EmptyState>
      )}
      <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {startable.slice(0, 6).map((form) => (
          <FormTile key={form.id} form={form} />
        ))}
      </ul>
    </>
  );
}

export function CatalogPage() {
  const forms = useForms();
  const me = useMe();
  const [query, setQuery] = useState("");
  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const byCategory = new Map<string, FormSummary[]>();
    for (const form of forms.data ?? []) {
      if (!form.publishedVersion && !form.canDesign) continue;
      if (needle && ![form.name, form.description ?? "", form.category ?? "", ...form.tags].some((text) => text.toLowerCase().includes(needle))) continue;
      const key = categoryLabel(form.category);
      byCategory.set(key, [...(byCategory.get(key) ?? []), form]);
    }
    return [...byCategory.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [forms.data, query]);

  return (
    <>
      <PageHeader
        title="Forms"
        description="Forms published for your organisation. What you can do with each depends on your roles and groups."
        actions={me.data?.capabilities.design && <a href={designHref} className={buttonClass}>Manage in builder</a>}
      />
      <label className="relative mb-6 block max-w-md">
        <span className="sr-only">Search forms</span>
        <Icon d={ICON.search} className="pointer-events-none absolute top-2.5 left-3 size-4 text-slate-400" />
        <input type="search" className={`${inputClass} pl-9`} placeholder="Search by name, category or tag" value={query} onChange={(e) => setQuery(e.target.value)} />
      </label>
      {forms.isLoading && <Loading />}
      <ErrorNote error={forms.error} />
      {forms.data && groups.length === 0 && <EmptyState title={query ? "No form matches" : "No forms yet"} />}
      <div className="space-y-8">
        {groups.map(([category, items]) => (
          <section key={category}>
            <h2 className="mb-3 text-xs font-semibold tracking-wider text-slate-500 uppercase">{category}</h2>
            <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {items.map((form) => (
                <FormTile key={form.id} form={form} />
              ))}
            </ul>
          </section>
        ))}
      </div>
    </>
  );
}

type Tab = "waiting" | "mine" | "all";

export function FormDetailPage({ formId }: { formId: string }) {
  const forms = useForms();
  const inbox = useInbox();
  const summary = forms.data?.find((form) => form.id === formId);
  const runtime = useRuntime(formId, { mode: "view" });
  const waiting = (inbox.data?.items ?? []).filter((item) => item.instance.formId === formId);
  const [tab, setTab] = useState<Tab | null>(null);
  const [state, setState] = useState("");
  const current: Tab = tab ?? (waiting.length ? "waiting" : summary?.canReview ? "all" : "mine");
  const instances = useInstances(formId, { mine: current === "mine", state: state || undefined, limit: 100 });

  if (forms.isLoading) return <Loading />;
  if (!summary) {
    return <EmptyState title="Form not found">It may have been removed, or it is not shared with your organisation.</EmptyState>;
  }
  const states = runtime.data?.workflow.states ?? [];
  const tabs: [Tab, string, number | undefined][] = [
    ["waiting", "Waiting for me", waiting.length],
    ["mine", "My submissions", undefined],
    ...(summary.canReview ? ([["all", "All submissions", undefined]] as [Tab, string, undefined][]) : []),
  ];

  return (
    <>
      <PageHeader
        eyebrow={
          <a href={formsHref} className="hover:text-slate-700">
            Forms / {categoryLabel(summary.category)}
          </a>
        }
        title={summary.name}
        description={summary.description}
        actions={
          <>
            {summary.canDesign && (
              <a href={builderHref(formId)} className={buttonClass}>
                <Icon d={ICON.design} /> Edit design
              </a>
            )}
            {fillable(summary) && (
              <a href={formHref(formId)} className={primaryButtonClass}>
                <Icon d={ICON.plus} /> Fill in
              </a>
            )}
          </>
        }
      />
      {!summary.publishedVersion && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
          This form is a draft: only designers can see it. Publish it in the builder to make it available.
        </p>
      )}
      {states.length > 0 && (
        <div className="mb-6 flex flex-wrap items-center gap-1.5 text-xs text-slate-500" aria-label="Workflow">
          <span className="mr-1">Workflow</span>
          {states.map((value, index) => (
            <span key={value} className="flex items-center gap-1.5">
              {index > 0 && <span aria-hidden="true">→</span>}
              <StateBadge state={value} />
            </span>
          ))}
        </div>
      )}

      <Card>
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-4 sm:px-5">
          <div role="tablist" className="-mb-px flex gap-4">
            {tabs.map(([key, label, count]) => (
              <button
                key={key}
                role="tab"
                type="button"
                aria-selected={current === key}
                onClick={() => setTab(key)}
                className={`border-b-2 py-3 text-sm font-medium ${current === key ? "border-indigo-600 text-indigo-700" : "border-transparent text-slate-500 hover:text-slate-800"}`}
              >
                {label}
                {count ? <span className="ml-1.5 rounded-full bg-indigo-600 px-1.5 text-[11px] text-white">{count}</span> : null}
              </button>
            ))}
          </div>
          {current !== "waiting" && states.length > 0 && (
            <select aria-label="Filter by state" className="my-2 rounded-md border border-slate-200 bg-white px-2 py-1 text-sm capitalize" value={state} onChange={(e) => setState(e.target.value)}>
              <option value="">All states</option>
              {states.map((value) => (
                <option key={value} value={value}>
                  {value.replace(/[-_]/g, " ")}
                </option>
              ))}
            </select>
          )}
        </div>
        {current === "waiting" ? (
          waiting.length ? <InstanceRows items={waiting} /> : <p className="px-5 py-6 text-sm text-slate-500">Nothing on this form is waiting for you.</p>
        ) : instances.isLoading ? (
          <div className="px-5 py-6"><Loading /></div>
        ) : instances.data?.items.length ? (
          <ul className="divide-y divide-slate-100">
            {instances.data.items.map((instance) => (
              <li key={instance.id}>
                <a href={formHref(formId, instance.id)} className="flex flex-wrap items-center gap-4 px-4 py-3 hover:bg-slate-50 sm:px-5">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium text-slate-900">{instanceTitle(instance.data, instance.id)}</p>
                    <p className="text-xs text-slate-500">
                      {current === "all" && <>by {instance.createdBy} · </>}updated <TimeAgo value={instance.updatedAt} />
                    </p>
                  </div>
                  <StateBadge state={instance.state} />
                </a>
              </li>
            ))}
          </ul>
        ) : (
          <div className="px-5 py-6 text-sm text-slate-500">
            <ErrorNote error={instances.error} />
            {!instances.error && (current === "mine" ? "You haven't filled this form in yet." : "No submissions yet.")}
          </div>
        )}
      </Card>
    </>
  );
}
