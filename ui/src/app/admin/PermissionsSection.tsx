/** Permissions: actions on resources (`org:app:resource[:part]`), held by roles, groups or users. */
import { useMemo, useState } from "react";
import {
  slugify,
  useDelete,
  useGroups,
  usePermissions,
  useResources,
  useRoles,
  useSavePermission,
  useUsers,
  type AdminMe,
  type Effect,
  type Permission,
} from "../../admin";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { adminHref, navigate } from "../router";
import { EmptyState, ErrorNote, Icon, ICON, Loading } from "../workspace/ui";
import { PermissionBuilder } from "./PermissionBuilder";
import { Chip, DeleteButton, Drawer, Field, MultiPicker, SearchBox, Section, Segmented, Toggle } from "./parts";

/** The resource a permission is about: `moh:smartai:lab-request:lab-result` -> `lab-request`. */
const resourceOf = (permission: Permission) => permission.resources[0]?.split(":")[2] ?? "—";

export function PermissionsSection({ me, item }: { me: AdminMe; item?: string }) {
  const permissions = usePermissions();
  const catalogue = useResources();
  const [filter, setFilter] = useState("");
  const [showGenerated, setShowGenerated] = useState(true);
  const caps = me.capabilities.permissions;
  const names = useMemo(() => new Map((catalogue.data ?? []).map((entry) => [entry.resource, entry.display_name])), [catalogue.data]);

  const grouped = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const rows = (permissions.data ?? []).filter(
      (p) =>
        (showGenerated || !p.generated) &&
        (!needle || [p.name, p.display_name, ...p.resources, ...p.actions, ...p.roles, ...p.groups].some((text) => text.toLowerCase().includes(needle))),
    );
    const byResource = new Map<string, Permission[]>();
    for (const row of rows) byResource.set(resourceOf(row), [...(byResource.get(resourceOf(row)) ?? []), row]);
    return [...byResource.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [permissions.data, filter, showGenerated]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <SearchBox value={filter} onChange={setFilter} placeholder="Find by resource, action or role" />
        <div className="w-56">
          <Toggle checked={showGenerated} onChange={setShowGenerated} label="Show generated" />
        </div>
        {caps.write && (
          <a href={adminHref("permissions", "new")} className={`${primaryButtonClass} ml-auto`}>
            <Icon d={ICON.plus} /> New permission
          </a>
        )}
      </div>
      <ErrorNote error={permissions.error} />
      {permissions.isLoading ? (
        <Loading />
      ) : !grouped.length ? (
        <EmptyState title={filter ? "No permission matches" : "No permissions yet"} />
      ) : (
        <div className="space-y-3">
          {grouped.map(([resource, rows]) => (
            <details key={resource} open={Boolean(filter) || grouped.length <= 4} className="group rounded-xl border border-slate-200 bg-white shadow-xs">
              <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3">
                <Icon d={ICON.chevron} className="size-3.5 text-slate-400 transition group-open:rotate-90" />
                <span className="font-medium text-slate-900">{names.get(resource) ?? resource}</span>
                <code className="text-xs text-slate-400">{resource}</code>
                <span className="ml-auto text-xs text-slate-500">{rows.length}</span>
              </summary>
              <ul className="divide-y divide-slate-100 border-t border-slate-100">
                {rows.map((p) => (
                  <li key={p.name}>
                    <a href={adminHref("permissions", p.name)} className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-3 hover:bg-slate-50">
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-2 text-sm font-medium text-slate-900">
                          <span className="truncate">{p.display_name || p.name}</span>
                          {p.effect === "deny" && <Chip tone="red">Deny</Chip>}
                          {!p.is_enabled && <Chip>Off</Chip>}
                        </span>
                        <code className="block truncate text-xs text-slate-500">{p.resources.join(", ")}</code>
                      </span>
                      <span className="flex flex-wrap gap-1">
                        {p.actions.map((action) => (
                          <Chip key={action} tone={p.effect === "deny" ? "red" : "emerald"}>
                            {action}
                          </Chip>
                        ))}
                      </span>
                      <span className="w-full text-xs text-slate-500 sm:w-48 sm:text-right">
                        {[...p.roles.map((r) => `role ${r}`), ...p.groups.map((g) => `group ${g}`), ...p.users.map((u) => u)].join(", ") || "Held by no one"}
                      </span>
                    </a>
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </div>
      )}
      {item === "new" && caps.write && <PermissionEditor me={me} />}
      {item && item !== "new" && permissions.data && <PermissionDrawer me={me} name={item} permissions={permissions.data} />}
    </div>
  );
}

const close = () => navigate(adminHref("permissions"));

function PermissionDrawer({ me, name, permissions }: { me: AdminMe; name: string; permissions: Permission[] }) {
  const permission = permissions.find((p) => p.name === name);
  if (!permission) {
    return (
      <Drawer title={name} onClose={close}>
        <ErrorNote error={new Error(`Permission ${name} was not found.`)} />
      </Drawer>
    );
  }
  return <PermissionEditor key={permission.name} me={me} permission={permission} />;
}

export function PermissionEditor({ me, permission }: { me: AdminMe; permission?: Permission }) {
  const caps = me.capabilities;
  const save = useSavePermission(permission?.name);
  const remove = useDelete("permissions");
  const catalogue = useResources();
  const roles = useRoles(caps.roles.read);
  const groups = useGroups(caps.groups.read);
  const users = useUsers({ limit: 500 }, caps.users.read);
  const [displayName, setDisplayName] = useState(permission?.display_name ?? "");
  const [nameText, setNameText] = useState("");
  const [description, setDescription] = useState(permission?.description ?? "");
  const [resources, setResources] = useState(permission?.resources ?? []);
  const [actions, setActions] = useState(permission?.actions ?? ["read"]);
  const [effect, setEffect] = useState<Effect>(permission?.effect ?? "allow");
  const [enabled, setEnabled] = useState(permission?.is_enabled ?? true);
  const [heldRoles, setHeldRoles] = useState(permission?.roles ?? []);
  const [heldGroups, setHeldGroups] = useState(permission?.groups ?? []);
  const [heldUsers, setHeldUsers] = useState(permission?.users ?? []);
  const suggested = slugify(displayName || `${resources[0]?.split(":").slice(2).join("-") ?? ""}-${actions.join("-")}`, 90);
  const name = permission?.name ?? (nameText || suggested);
  const editable = permission ? caps.permissions.update : caps.permissions.write;
  const valid = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(name) && resources.length > 0 && actions.length > 0;

  const submit = () => {
    const body = {
      display_name: displayName || name,
      description,
      resources,
      actions,
      effect,
      is_enabled: enabled,
      roles: heldRoles,
      groups: heldGroups,
      users: heldUsers,
    };
    save.mutate(permission ? body : { ...body, name }, { onSuccess: (saved) => !permission && navigate(adminHref("permissions", saved.name)) });
  };

  return (
    <Drawer
      wide
      title={permission ? permission.display_name || permission.name : "New permission"}
      subtitle={permission ? <code>{permission.name}</code> : "Say what can be done, on what, and who may do it."}
      onClose={close}
      footer={
        <>
          {permission && caps.permissions.delete && (
            <DeleteButton label="Delete permission" pending={remove.isPending} onConfirm={() => remove.mutate(permission.name, { onSuccess: close })} />
          )}
          <button type="button" className={buttonClass} onClick={close}>
            Close
          </button>
          {editable && (
            <button type="button" className={primaryButtonClass} disabled={!valid || save.isPending} onClick={submit}>
              {save.isPending ? "Saving…" : permission ? "Save changes" : "Create permission"}
            </button>
          )}
        </>
      }
    >
      <div className="space-y-6">
        <ErrorNote error={save.error ?? remove.error} />
        {save.isSuccess && (
          <p role="status" className="text-sm text-emerald-700">
            Saved.
          </p>
        )}
        {permission?.generated && (
          <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600">
            {permission.description} You can change it; provisioning never overwrites existing permissions.
          </p>
        )}
        <Section title="What">
          {catalogue.isLoading ? (
            <Loading />
          ) : (
            <PermissionBuilder me={me} catalogue={catalogue.data ?? []} resources={resources} actions={actions} onResources={setResources} onActions={setActions} />
          )}
          <div className="flex flex-wrap items-center gap-4">
            <Segmented
              label="Effect"
              value={effect}
              onChange={setEffect}
              options={[
                { value: "allow", label: "Allow" },
                { value: "deny", label: "Deny" },
              ]}
            />
            {effect === "deny" && <span className="text-xs text-red-600">A deny overrides every allow, whatever role grants it.</span>}
          </div>
        </Section>
        <Section title="Who" description="Roles, groups or individual people holding this permission.">
          <div className="grid gap-4">
            <Field label="Roles">
              <MultiPicker
                label="Roles"
                disabled={!editable}
                value={heldRoles}
                onChange={setHeldRoles}
                placeholder="Add a role…"
                options={(roles.data ?? []).map((role) => ({ value: role.name, label: role.display_name || role.name, hint: role.name }))}
              />
            </Field>
            <Field label="Groups">
              <MultiPicker
                label="Groups"
                tone="slate"
                disabled={!editable}
                value={heldGroups}
                onChange={setHeldGroups}
                placeholder="Add a group…"
                options={(groups.data ?? []).map((group) => ({ value: group.name, label: group.display_name || group.name, hint: group.name }))}
              />
            </Field>
            <Field label="People" hint="Prefer roles and groups; individual grants are hard to keep track of.">
              <MultiPicker
                label="People"
                tone="amber"
                disabled={!editable}
                value={heldUsers}
                onChange={setHeldUsers}
                placeholder="Add a person…"
                options={(users.data?.items ?? []).map((user) => ({ value: user.name, label: user.display_name || user.name, hint: user.email || user.name }))}
              />
            </Field>
          </div>
        </Section>
        <Section title="Details">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name" htmlFor="pm-display">
              <input id="pm-display" className={inputClass} disabled={!editable} value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="e.g. Approve lab results" />
            </Field>
            <Field label="Identifier" htmlFor="pm-name" hint={permission ? "Fixed once created." : undefined}>
              <input id="pm-name" className={inputClass} disabled={Boolean(permission)} value={name} onChange={(event) => setNameText(event.target.value)} />
            </Field>
            <div className="sm:col-span-2">
              <Field label="Description" htmlFor="pm-description">
                <textarea id="pm-description" rows={2} className={inputClass} disabled={!editable} value={description} onChange={(event) => setDescription(event.target.value)} />
              </Field>
            </div>
          </div>
          <Toggle checked={enabled} onChange={setEnabled} label="Enabled" description="A disabled permission grants (or denies) nothing." />
        </Section>
      </div>
    </Drawer>
  );
}
