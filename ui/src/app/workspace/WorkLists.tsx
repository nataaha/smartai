/** Work across forms: the inbox (steps waiting for me) and my submissions. */
import { useMemo, useState } from "react";
import { useInbox, useMyInstances, type InboxItem } from "../../forms";
import { formHref, formsHref } from "../router";
import { Card, EmptyState, ErrorNote, instanceTitle, Loading, PageHeader, StateBadge, TimeAgo } from "./ui";

export function InstanceRows({ items, showActions = true, showOwner = true }: { items: InboxItem[]; showActions?: boolean; showOwner?: boolean }) {
  return (
    <ul className="divide-y divide-slate-100">
      {items.map(({ instance, formName, availableTransitions }) => (
        <li key={instance.id}>
          <a
            href={formHref(instance.formId, instance.id)}
            className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 hover:bg-slate-50 sm:px-5"
          >
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-slate-900">{instanceTitle(instance.data, instance.id)}</p>
              <p className="truncate text-xs text-slate-500">
                {formName}
                {showOwner && <> · by {instance.createdBy}</>} · updated <TimeAgo value={instance.updatedAt} />
              </p>
            </div>
            {showActions && availableTransitions.length > 0 && (
              <span className="hidden text-xs text-slate-500 md:inline">
                Next: <span className="font-medium text-slate-700">{availableTransitions.map((t) => t.label).join(" · ")}</span>
              </span>
            )}
            <StateBadge state={instance.state} />
          </a>
        </li>
      ))}
    </ul>
  );
}

/** Tabs of forms, so a long inbox can be narrowed to one form. */
function FormFilter({ items, value, onChange }: { items: InboxItem[]; value: string; onChange: (formId: string) => void }) {
  const forms = useMemo(() => {
    const counts = new Map<string, { name: string; count: number }>();
    for (const item of items) {
      const entry = counts.get(item.instance.formId) ?? { name: item.formName, count: 0 };
      counts.set(item.instance.formId, { ...entry, count: entry.count + 1 });
    }
    return [...counts.entries()];
  }, [items]);
  if (forms.length < 2) return null;
  const chip = (active: boolean) =>
    `rounded-full px-3 py-1 text-xs font-medium ring-1 ring-inset ${active ? "bg-indigo-600 text-white ring-indigo-600" : "bg-white text-slate-600 ring-slate-200 hover:bg-slate-50"}`;
  return (
    <div className="mb-4 flex flex-wrap gap-2" role="group" aria-label="Filter by form">
      <button type="button" className={chip(value === "")} onClick={() => onChange("")}>
        All ({items.length})
      </button>
      {forms.map(([formId, { name, count }]) => (
        <button key={formId} type="button" className={chip(value === formId)} onClick={() => onChange(formId)}>
          {name} ({count})
        </button>
      ))}
    </div>
  );
}

export function InboxPage() {
  const inbox = useInbox();
  const [formId, setFormId] = useState("");
  const items = inbox.data?.items ?? [];
  const shown = formId ? items.filter((item) => item.instance.formId === formId) : items;
  return (
    <>
      <PageHeader
        title="Inbox"
        description="Submissions waiting for a step you can take — reviews, approvals, and your own forms sent back to you."
      />
      {inbox.isLoading && <Loading />}
      <ErrorNote error={inbox.error} />
      {inbox.data && items.length === 0 && (
        <EmptyState title="You're all caught up">Nothing is waiting for you. New submissions you can review will appear here.</EmptyState>
      )}
      {items.length > 0 && (
        <>
          <FormFilter items={items} value={formId} onChange={setFormId} />
          <Card>
            <InstanceRows items={shown} />
          </Card>
        </>
      )}
    </>
  );
}

export function SubmissionsPage() {
  const [state, setState] = useState("");
  const mine = useMyInstances({ limit: 200 });
  const all = mine.data?.items ?? [];
  // Each form has its own workflow: offer the states that actually occur.
  const states = [...new Set(all.map((item) => item.instance.state))];
  const items = state ? all.filter((item) => item.instance.state === state) : all;
  const chip = (active: boolean) =>
    `rounded-full px-3 py-1 text-xs font-medium capitalize ring-1 ring-inset ${
      active ? "bg-indigo-600 text-white ring-indigo-600" : "bg-white text-slate-600 ring-slate-200 hover:bg-slate-50"
    }`;
  return (
    <>
      <PageHeader title="My submissions" description="Everything you have started, across forms, newest first." />
      {states.length > 1 && (
        <div className="mb-4 flex flex-wrap gap-2" role="group" aria-label="Filter by state">
          <button type="button" className={chip(state === "")} onClick={() => setState("")}>
            All ({all.length})
          </button>
          {states.map((value) => (
            <button key={value} type="button" className={chip(state === value)} onClick={() => setState(value)}>
              {value.replace(/[-_]/g, " ")} ({all.filter((item) => item.instance.state === value).length})
            </button>
          ))}
        </div>
      )}
      {mine.isLoading && <Loading />}
      <ErrorNote error={mine.error} />
      {mine.data && all.length === 0 && (
        <EmptyState title="No submissions yet" action={<a href={formsHref} className="text-sm font-medium text-indigo-600 hover:text-indigo-500">Browse forms →</a>}>
          Forms you fill in appear here, with where they are in their review.
        </EmptyState>
      )}
      {items.length > 0 && (
        <Card>
          <InstanceRows items={items} showOwner={false} />
          {mine.data && mine.data.total > all.length && (
            <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">Showing the latest {all.length} of {mine.data.total}.</p>
          )}
        </Card>
      )}
    </>
  );
}
