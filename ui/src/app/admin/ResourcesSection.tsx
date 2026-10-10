/**
 * What permissions can be about: platform areas, forms (sub-forms as parts) and
 * connections. Each form and connection gets default roles, a team group and
 * permissions when it is created; older ones are set up from here.
 */
import { useMemo, useState } from "react";
import { useProvision, useResources, useRoles, type AdminMe, type ResourceEntry } from "../../admin";
import { buttonClass } from "../../forms/context";
import { adminHref } from "../router";
import { EmptyState, ErrorNote, Icon, ICON, Loading } from "../workspace/ui";
import { KIND_LABELS } from "./PermissionBuilder";
import { Chip, plural, SearchBox } from "./parts";

const KIND_ORDER: ResourceEntry["kind"][] = ["form", "integration", "dashboard", "custom", "system"];

function LevelList({ me, entry }: { me: AdminMe; entry: ResourceEntry }) {
  const roles = useRoles();
  const byName = new Map((roles.data ?? []).map((role) => [role.name, role]));
  const levels = me.levels[entry.kind] ?? [];
  return (
    <div className="space-y-3 border-t border-slate-100 bg-slate-50/50 px-4 py-3">
      <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {levels.map((level, index) => {
          const name = entry.roles[index];
          const role = byName.get(name);
          const holders = role ? role.users.length + role.groups.length : 0;
          return (
            <li key={level.level}>
              <a href={adminHref("roles", name)} className="block rounded-lg border border-slate-200 bg-white px-3 py-2 hover:border-indigo-200">
                <span className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-slate-900">{level.label}</span>
                  <span className="text-xs text-slate-500">{plural(holders, "holder")}</span>
                </span>
                <span className="mt-1 flex flex-wrap gap-1">
                  {level.actions.map((action) => (
                    <Chip key={action} tone="emerald">
                      {action}
                    </Chip>
                  ))}
                </span>
              </a>
            </li>
          );
        })}
      </ul>
      <div className="flex flex-wrap gap-2 text-sm">
        {entry.group && (
          <a href={adminHref("groups", entry.group)} className={buttonClass}>
            <Icon d={ICON.group} /> Team group
          </a>
        )}
        <a href={adminHref("permissions")} className={buttonClass}>
          <Icon d={ICON.key} /> All permissions
        </a>
      </div>
    </div>
  );
}

function ResourceRow({ me, entry }: { me: AdminMe; entry: ResourceEntry }) {
  const provision = useProvision();
  const [open, setOpen] = useState(false);
  const canProvision = me.capabilities.roles.write && me.capabilities.groups.write && me.capabilities.permissions.write;
  const provisionable = entry.kind !== "system";
  return (
    <li>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-slate-900">{entry.display_name}</span>
          <code className="block truncate text-xs text-slate-500">{entry.key}</code>
          {entry.subresources.length > 0 && (
            <span className="mt-1 flex flex-wrap items-center gap-1 text-xs text-slate-500">
              Parts:
              {entry.subresources.map((part) => (
                <Chip key={part.name}>{part.display_name || part.name}</Chip>
              ))}
            </span>
          )}
        </span>
        {provisionable &&
          (entry.provisioned ? (
            <button type="button" className={buttonClass} aria-expanded={open} onClick={() => setOpen(!open)}>
              <Icon d={ICON.check} className="size-4 text-emerald-600" /> Access set up
              <Icon d={ICON.chevronDown} className={`size-4 transition ${open ? "rotate-180" : ""}`} />
            </button>
          ) : canProvision ? (
            <button
              type="button"
              className={buttonClass}
              disabled={provision.isPending}
              onClick={() =>
                provision.mutate(
                  { kind: entry.kind, resource: entry.resource, sub: entry.sub, display_name: entry.display_name },
                  { onSuccess: () => setOpen(true) },
                )
              }
            >
              <Icon d={ICON.sparkle} /> {provision.isPending ? "Setting up…" : "Set up access"}
            </button>
          ) : (
            <Chip tone="amber">Not set up</Chip>
          ))}
      </div>
      {provision.error && (
        <div className="px-4 pb-3">
          <ErrorNote error={provision.error} />
        </div>
      )}
      {open && entry.provisioned && <LevelList me={me} entry={entry} />}
    </li>
  );
}

export function ResourcesSection({ me }: { me: AdminMe }) {
  const resources = useResources();
  const [filter, setFilter] = useState("");
  const grouped = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const rows = (resources.data ?? []).filter((entry) => !needle || [entry.display_name, entry.key].some((text) => text.toLowerCase().includes(needle)));
    return KIND_ORDER.map((kind) => [kind, rows.filter((entry) => entry.kind === kind)] as const).filter(([, items]) => items.length);
  }, [resources.data, filter]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <SearchBox value={filter} onChange={setFilter} placeholder="Find a form or connection" />
        <p className="text-sm text-slate-500">
          Keys read <code>organisation:application:resource[:part]:action</code>.
        </p>
      </div>
      <ErrorNote error={resources.error} />
      {resources.isLoading ? (
        <Loading />
      ) : !grouped.length ? (
        <EmptyState title="Nothing found" />
      ) : (
        grouped.map(([kind, items]) => (
          <section key={kind} className="rounded-xl border border-slate-200 bg-white shadow-xs">
            <h2 className="border-b border-slate-100 px-4 py-2.5 text-xs font-semibold tracking-wider text-slate-500 uppercase">
              {KIND_LABELS[kind]} <span className="font-normal text-slate-400">({items.length})</span>
            </h2>
            <ul className="divide-y divide-slate-100">
              {items.map((entry) => (
                <ResourceRow key={entry.key} me={me} entry={entry} />
              ))}
            </ul>
          </section>
        ))
      )}
    </div>
  );
}
