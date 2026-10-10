/** Forms the caller can design: drafts and published versions, with their status. */
import { useInstallSample, useForms, useMe, useSamples } from "../../forms";
import { buttonClass, primaryButtonClass } from "../../forms/context";
import { builderHref, formDetailHref } from "../router";
import { Card, EmptyState, ErrorNote, Icon, ICON, Loading, PageHeader, StateBadge, TimeAgo } from "../workspace/ui";

/** Ready-made sets of linked forms, installed into the designer's organisation. */
function Samples() {
  const samples = useSamples();
  const install = useInstallSample();
  if (!samples.data?.length) return null;
  const result = install.data;
  return (
    <section className="mt-8" aria-label="Samples">
      <h2 className="mb-3 text-sm font-semibold text-slate-900">Samples</h2>
      <ul className="grid gap-4 sm:grid-cols-2">
        {samples.data.map((sample) => (
          <li key={sample.id} className="flex flex-col rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <span className="text-base font-semibold text-slate-900">{sample.name}</span>
            {sample.description && <span className="mt-1 text-sm text-slate-600">{sample.description}</span>}
            <span className="mt-2 text-xs text-slate-500">{sample.forms.length} linked forms</span>
            {result?.sample === sample.id ? (
              <p className="mt-4 text-sm text-emerald-700">
                {result.installed.length ? `Installed and published ${result.installed.length} forms.` : "Already installed."}
                {result.skipped.length > 0 && result.installed.length > 0 && ` Kept ${result.skipped.length} that already existed.`}{" "}
                <a href={formDetailHref(result.main)} className="font-medium underline">
                  Open it
                </a>{" "}
                ·{" "}
                <a href={builderHref(result.main)} className="font-medium underline">
                  See its design
                </a>
              </p>
            ) : (
              <div className="mt-4">
                <button type="button" className={buttonClass} disabled={install.isPending} onClick={() => install.mutate(sample.id)}>
                  {install.isPending && install.variables === sample.id ? "Installing…" : "Install sample"}
                </button>
              </div>
            )}
            {install.error && install.variables === sample.id && (
              <div className="mt-2">
                <ErrorNote error={install.error} />
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function DesignListPage() {
  const me = useMe();
  const forms = useForms();
  const mine = (forms.data ?? []).filter((form) => form.canDesign);
  const organization = me.data?.user.organization;

  if (me.data && !me.data.capabilities.design) {
    return <EmptyState title="You can't design forms">Ask an administrator to give you the form designer role in Casdoor.</EmptyState>;
  }
  return (
    <>
      <PageHeader
        title="Form builder"
        description={
          me.data?.capabilities.manageAllOrganizations
            ? "Forms you create here are shared with every organisation."
            : `Design forms for ${organization ?? "your organisation"}. Publishing makes a version available to the people its access settings name.`
        }
        actions={
          <a href={builderHref()} className={primaryButtonClass}>
            <Icon d={ICON.plus} /> New form
          </a>
        }
      />
      {forms.isLoading && <Loading />}
      <ErrorNote error={forms.error} />
      {forms.data && mine.length === 0 && (
        <EmptyState title="No forms yet" action={<a href={builderHref()} className={primaryButtonClass}>Create a form</a>}>
          Start from a blank form or a template, then publish it for your organisation.
        </EmptyState>
      )}
      {mine.length > 0 && (
        <Card className="overflow-hidden">
          <table className="min-w-full divide-y divide-slate-100 text-sm">
            <thead className="bg-slate-50 text-left text-xs text-slate-500">
              <tr>
                <th className="px-5 py-2.5 font-medium">Form</th>
                <th className="hidden px-3 py-2.5 font-medium md:table-cell">Category</th>
                <th className="px-3 py-2.5 font-medium">Latest</th>
                <th className="hidden px-3 py-2.5 font-medium sm:table-cell">Live</th>
                <th className="hidden px-3 py-2.5 font-medium lg:table-cell">Updated</th>
                <th className="px-5 py-2.5" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {mine.map((form) => (
                <tr key={form.id} className="hover:bg-slate-50">
                  <td className="px-5 py-3">
                    <a href={builderHref(form.id)} className="font-medium text-slate-900 hover:text-indigo-700">
                      {form.name}
                    </a>
                    <div className="font-mono text-xs text-slate-400">
                      {form.id}
                      {form.organization === null && <span className="ml-2 font-sans text-slate-500">· Shared</span>}
                    </div>
                  </td>
                  <td className="hidden px-3 py-3 text-slate-600 capitalize md:table-cell">{form.category ?? "—"}</td>
                  <td className="px-3 py-3">
                    <span className="flex items-center gap-2">
                      v{form.version} <StateBadge state={form.status} />
                    </span>
                  </td>
                  <td className="hidden px-3 py-3 text-slate-600 sm:table-cell">{form.publishedVersion ? `v${form.publishedVersion}` : "Not published"}</td>
                  <td className="hidden px-3 py-3 text-slate-500 lg:table-cell">
                    <TimeAgo value={form.updatedAt} />
                  </td>
                  <td className="px-5 py-3 text-right whitespace-nowrap">
                    {form.publishedVersion && (
                      <a href={formDetailHref(form.id)} className="mr-3 text-sm font-medium text-slate-500 hover:text-slate-800">
                        Open
                      </a>
                    )}
                    <a href={builderHref(form.id)} className={buttonClass}>
                      Edit
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      <Samples />
    </>
  );
}
