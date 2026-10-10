/** Roles: bundles of permissions, held by users or by whole groups, which can include other roles. */
import { useMemo, useState } from "react";
import {
  slugify,
  useDelete,
  useGroups,
  usePermissions,
  useResources,
  useRoles,
  useSavePermission,
  useSaveRole,
  useUsers,
  type AdminMe,
  type Role,
} from "../../admin";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { adminHref, navigate } from "../router";
import { EmptyState, ErrorNote, Icon, ICON, Loading } from "../workspace/ui";
import { PermissionBuilder } from "./PermissionBuilder";
import { Chip, DeleteButton, Drawer, Field, MultiPicker, plural, SearchBox, Section, Toggle } from "./parts";

/** `form-lab-request-approver` -> `form-lab-request`: the resource a generated role belongs to. */
const generatedFamily = (role: Role) => role.name.replace(/-[a-z]+$/, "");

function RoleCard({ role }: { role: Role }) {
  const members = role.users.length + role.groups.length;
  return (
    <li>
      <a
        href={adminHref("roles", role.name)}
        className="flex h-full flex-col rounded-xl border border-slate-200 bg-white p-4 shadow-xs transition hover:border-indigo-200 hover:shadow-md"
      >
        <span className="flex items-start justify-between gap-2">
          <span className="min-w-0">
            <span className="block truncate font-medium text-slate-900">{role.display_name || role.name}</span>
            <code className="block truncate text-xs text-slate-500">{role.name}</code>
          </span>
          {!role.is_enabled && <Chip tone="red">Off</Chip>}
        </span>
        {role.description && !role.generated && <span className="mt-2 line-clamp-2 text-sm text-slate-600">{role.description}</span>}
        <span className="mt-auto flex flex-wrap gap-3 pt-3 text-xs text-slate-500">
          <span className="inline-flex items-center gap-1">
            <Icon d={ICON.users} className="size-3.5" /> {plural(members, "holder")}
          </span>
          <span className="inline-flex items-center gap-1">
            <Icon d={ICON.key} className="size-3.5" /> {plural(role.permissions.length, "permission")}
          </span>
          {role.roles.length > 0 && <span>includes {role.roles.join(", ")}</span>}
        </span>
      </a>
    </li>
  );
}

export function RolesSection({ me, item }: { me: AdminMe; item?: string }) {
  const roles = useRoles();
  const [filter, setFilter] = useState("");
  const caps = me.capabilities.roles;

  const { custom, families } = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const visible = (roles.data ?? []).filter(
      (role) => !needle || [role.name, role.display_name, role.description].some((text) => text.toLowerCase().includes(needle)),
    );
    const families = new Map<string, Role[]>();
    for (const role of visible.filter((r) => r.generated)) {
      const family = generatedFamily(role);
      families.set(family, [...(families.get(family) ?? []), role]);
    }
    return { custom: visible.filter((role) => !role.generated), families: [...families.entries()] };
  }, [roles.data, filter]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <SearchBox value={filter} onChange={setFilter} placeholder="Find a role" />
        {caps.write && (
          <a href={adminHref("roles", "new")} className={`${primaryButtonClass} ml-auto`}>
            <Icon d={ICON.plus} /> New role
          </a>
        )}
      </div>
      <ErrorNote error={roles.error} />
      {roles.isLoading ? (
        <Loading />
      ) : !custom.length && !families.length ? (
        <EmptyState title={filter ? "No role matches" : "No roles yet"}>Roles appear here as forms and connections are created, or create your own.</EmptyState>
      ) : (
        <>
          {custom.length > 0 && (
            <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {custom.map((role) => (
                <RoleCard key={role.name} role={role} />
              ))}
            </ul>
          )}
          {families.length > 0 && (
            <div className="space-y-2">
              <h2 className="text-xs font-semibold tracking-wider text-slate-400 uppercase">Created for forms and integrations</h2>
              {families.map(([family, members]) => (
                <details key={family} open={Boolean(filter) || families.length <= 2} className="group rounded-xl border border-slate-200 bg-white">
                  <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-sm">
                    <Icon d={ICON.chevron} className="size-3.5 text-slate-400 transition group-open:rotate-90" />
                    <span className="font-medium text-slate-900">{(members[0].display_name || family).split(" · ")[0]}</span>
                    <code className="text-xs text-slate-400">{family}</code>
                    <span className="ml-auto text-xs text-slate-500">
                      {plural(members.reduce((sum, role) => sum + role.users.length + role.groups.length, 0), "holder")}
                    </span>
                  </summary>
                  <ul className="grid gap-3 border-t border-slate-100 p-3 sm:grid-cols-2 xl:grid-cols-3">
                    {members.map((role) => (
                      <RoleCard key={role.name} role={role} />
                    ))}
                  </ul>
                </details>
              ))}
            </div>
          )}
        </>
      )}
      {item === "new" && caps.write && <RoleDrawer me={me} />}
      {item && item !== "new" && <RoleDrawer me={me} name={item} />}
    </div>
  );
}

const close = () => navigate(adminHref("roles"));

function RoleDrawer({ me, name }: { me: AdminMe; name?: string }) {
  const roles = useRoles();
  const role = name ? roles.data?.find((r) => r.name === name) : undefined;
  if (name && roles.isLoading) return null;
  if (name && !role) {
    return (
      <Drawer title={name} onClose={close}>
        <ErrorNote error={new Error(`Role ${name} was not found.`)} />
      </Drawer>
    );
  }
  return <RoleEditor key={role?.name ?? "new"} me={me} role={role} allRoles={roles.data ?? []} />;
}

function RoleEditor({ me, role, allRoles }: { me: AdminMe; role?: Role; allRoles: Role[] }) {
  const caps = me.capabilities;
  const save = useSaveRole(role?.name);
  const remove = useDelete("roles");
  const users = useUsers({ limit: 500 }, caps.users.read);
  const groups = useGroups(caps.groups.read);
  const permissions = usePermissions(caps.permissions.read);
  const [displayName, setDisplayName] = useState(role?.display_name ?? "");
  const [nameText, setNameText] = useState("");
  const [description, setDescription] = useState(role?.description ?? "");
  const [enabled, setEnabled] = useState(role?.is_enabled ?? true);
  const [members, setMembers] = useState(role?.users ?? []);
  const [memberGroups, setMemberGroups] = useState(role?.groups ?? []);
  const [included, setIncluded] = useState(role?.roles ?? []);
  const [held, setHeld] = useState(role?.permissions ?? []);
  const name = role?.name ?? (nameText || slugify(displayName));
  const editable = role ? caps.roles.update : caps.roles.write;

  const submit = () => {
    const body = {
      display_name: displayName,
      description,
      is_enabled: enabled,
      users: members,
      groups: memberGroups,
      roles: included,
      ...(caps.permissions.update && { permissions: held }),
    };
    save.mutate(role ? body : { ...body, name }, { onSuccess: (saved) => !role && navigate(adminHref("roles", saved.name)) });
  };

  return (
    <Drawer
      wide
      title={role ? role.display_name || role.name : "New role"}
      subtitle={role ? <code>{role.name}</code> : "A role bundles permissions; give it to people or to whole groups."}
      onClose={close}
      footer={
        <>
          {role && caps.roles.delete && <DeleteButton label="Delete role" pending={remove.isPending} onConfirm={() => remove.mutate(role.name, { onSuccess: close })} />}
          <button type="button" className={buttonClass} onClick={close}>
            Close
          </button>
          {editable && (
            <button type="button" className={primaryButtonClass} disabled={save.isPending || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(name)} onClick={submit}>
              {save.isPending ? "Saving…" : role ? "Save changes" : "Create role"}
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
        <Section title="About">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name" htmlFor="r-display">
              <input id="r-display" className={inputClass} disabled={!editable} value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="e.g. Ward nurse" />
            </Field>
            <Field label="Identifier" htmlFor="r-name" hint={role ? "Fixed once created." : "Letters, digits, dashes."}>
              <input id="r-name" className={inputClass} disabled={Boolean(role)} value={name} onChange={(event) => setNameText(event.target.value)} />
            </Field>
            <div className="sm:col-span-2">
              <Field label="Description" htmlFor="r-description">
                <textarea id="r-description" rows={2} className={inputClass} disabled={!editable} value={description} onChange={(event) => setDescription(event.target.value)} />
              </Field>
            </div>
          </div>
          {role && <Toggle checked={enabled} onChange={setEnabled} label="Enabled" description="A disabled role grants nothing." />}
        </Section>
        <Section title="Held by" description="People with the role directly, and groups whose members all hold it.">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Users">
              <MultiPicker
                label="Users"
                disabled={!editable}
                value={members}
                onChange={setMembers}
                placeholder="Add people…"
                options={(users.data?.items ?? []).map((user) => ({ value: user.name, label: user.display_name || user.name, hint: user.email || user.name }))}
              />
            </Field>
            <Field label="Groups">
              <MultiPicker
                label="Groups"
                tone="slate"
                disabled={!editable}
                value={memberGroups}
                onChange={setMemberGroups}
                placeholder="Add groups…"
                options={(groups.data ?? []).map((group) => ({ value: group.name, label: group.display_name || group.name, hint: `${group.members.length} members` }))}
              />
            </Field>
          </div>
        </Section>
        <Section title="Includes" description="Holders of this role also get everything these roles grant.">
          <MultiPicker
            label="Included roles"
            tone="violet"
            disabled={!editable}
            value={included}
            onChange={setIncluded}
            placeholder="Include a role…"
            options={allRoles.filter((r) => r.name !== role?.name).map((r) => ({ value: r.name, label: r.display_name || r.name, hint: r.name }))}
          />
        </Section>
        {caps.permissions.read && (
          <Section title="Permissions" description="What holders can do.">
            <MultiPicker
              label="Permissions"
              tone="emerald"
              disabled={!editable || !caps.permissions.update}
              value={held}
              onChange={setHeld}
              placeholder="Attach a permission…"
              options={(permissions.data ?? []).map((p) => ({ value: p.name, label: p.display_name || p.name, hint: p.resources[0] }))}
            />
            {role && caps.permissions.write && <QuickGrant me={me} role={role} onCreated={(permission) => setHeld((current) => [...current, permission])} />}
          </Section>
        )}
      </div>
    </Drawer>
  );
}

/** A new permission for this role, built in place. */
function QuickGrant({ me, role, onCreated }: { me: AdminMe; role: Role; onCreated: (name: string) => void }) {
  const [open, setOpen] = useState(false);
  const [resources, setResources] = useState<string[]>([]);
  const [actions, setActions] = useState<string[]>(["read"]);
  const catalogue = useResources(open);
  const save = useSavePermission();
  if (!open) {
    return (
      <button type="button" className={buttonClass} onClick={() => setOpen(true)}>
        <Icon d={ICON.plus} /> Grant something new
      </button>
    );
  }
  const name = slugify(`${role.name}-${resources[0]?.split(":").slice(2).join("-") ?? ""}-${actions.join("-")}`, 90);
  return (
    <div className="space-y-3 rounded-xl border border-indigo-100 bg-indigo-50/40 p-4">
      <ErrorNote error={save.error} />
      {catalogue.isLoading ? <Loading /> : <PermissionBuilder me={me} catalogue={catalogue.data ?? []} resources={resources} actions={actions} onResources={setResources} onActions={setActions} />}
      <div className="flex justify-end gap-2">
        <button type="button" className={buttonClass} onClick={() => setOpen(false)}>
          Cancel
        </button>
        <button
          type="button"
          className={primaryButtonClass}
          disabled={!resources.length || !actions.length || save.isPending}
          onClick={() =>
            save.mutate(
              { name, display_name: `${role.display_name || role.name}: ${actions.join(", ")}`, resources, actions, roles: [role.name] },
              {
                onSuccess: (permission) => {
                  onCreated(permission.name);
                  setOpen(false);
                  setResources([]);
                },
              },
            )
          }
        >
          {save.isPending ? "Granting…" : "Grant to this role"}
        </button>
      </div>
    </div>
  );
}
