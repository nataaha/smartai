/** People of the organisation: find them, change their groups and roles, see what they can do and why. */
import { useState } from "react";
import {
  groupGrants,
  slugify,
  useDelete,
  useGroups,
  useRoles,
  useSaveUser,
  useUser,
  useUserAccess,
  useUsers,
  viaLabel,
  type AdminMe,
  type AdminUser,
  type UserQuery,
} from "../../admin";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { adminHref, navigate } from "../router";
import { Card, EmptyState, ErrorNote, Icon, ICON, Loading } from "../workspace/ui";
import { Avatar, Chip, ChipList, DeleteButton, Drawer, Field, MultiPicker, SearchBox, Section, Segmented, Toggle } from "./parts";

const PAGE = 25;
/** `inputClass` sized to its content, for the filter row. */
const filterClass = inputClass.replace("w-full", "w-auto");

export function UsersSection({ me, item }: { me: AdminMe; item?: string }) {
  const [query, setQuery] = useState<UserQuery>({});
  const [offset, setOffset] = useState(0);
  const users = useUsers({ ...query, offset, limit: PAGE });
  const roles = useRoles(me.capabilities.roles.read);
  const groups = useGroups(me.capabilities.groups.read);
  const caps = me.capabilities.users;
  const set = (change: Partial<UserQuery>) => {
    setQuery((current) => ({ ...current, ...change }));
    setOffset(0);
  };
  const total = users.data?.total ?? 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <SearchBox value={query.q ?? ""} onChange={(q) => set({ q })} placeholder="Search name, email or phone" />
        <select aria-label="Group" value={query.group ?? ""} onChange={(event) => set({ group: event.target.value || undefined })} className={filterClass}>
          <option value="">All groups</option>
          {groups.data?.map((group) => (
            <option key={group.name} value={group.name}>
              {group.display_name || group.name}
            </option>
          ))}
        </select>
        <select aria-label="Role" value={query.role ?? ""} onChange={(event) => set({ role: event.target.value || undefined })} className={filterClass}>
          <option value="">All roles</option>
          {roles.data?.map((role) => (
            <option key={role.name} value={role.name}>
              {role.display_name || role.name}
            </option>
          ))}
        </select>
        <Segmented
          label="Status"
          value={query.status ?? "all"}
          onChange={(value) => set({ status: value === "all" ? undefined : value })}
          options={[
            { value: "all", label: "All" },
            { value: "active", label: "Active" },
            { value: "disabled", label: "Disabled" },
          ]}
        />
        {caps.write && (
          <a href={adminHref("users", "new")} className={`${primaryButtonClass} ml-auto`}>
            <Icon d={ICON.plus} /> New user
          </a>
        )}
      </div>

      <ErrorNote error={users.error} />
      {users.isLoading ? (
        <Loading />
      ) : !users.data?.items.length ? (
        <EmptyState title={query.q || query.group || query.role ? "No one matches" : "No users yet"}>
          {caps.write ? "Create the first user, or let people register and approve them here." : undefined}
        </EmptyState>
      ) : (
        <Card className="overflow-hidden">
          <table className="w-full text-sm">
            <thead className="hidden bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase md:table-header-group">
              <tr>
                <th className="px-4 py-2.5">User</th>
                <th className="px-4 py-2.5">Groups</th>
                <th className="px-4 py-2.5">Roles</th>
                <th className="px-4 py-2.5">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {users.data.items.map((user) => (
                <UserRow key={user.name} user={user} />
              ))}
            </tbody>
          </table>
          <div className="flex items-center justify-between border-t border-slate-100 px-4 py-2.5 text-xs text-slate-500">
            <span>
              {offset + 1}–{Math.min(offset + PAGE, total)} of {total}
            </span>
            <span className="flex gap-2">
              <button type="button" className={buttonClass} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                Previous
              </button>
              <button type="button" className={buttonClass} disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>
                Next
              </button>
            </span>
          </div>
        </Card>
      )}

      {item === "new" && caps.write && <NewUserDrawer me={me} />}
      {item && item !== "new" && <UserDrawer me={me} name={item} />}
    </div>
  );
}

function UserRow({ user }: { user: AdminUser }) {
  const open = () => navigate(adminHref("users", user.name));
  return (
    <tr className="cursor-pointer hover:bg-slate-50" onClick={open}>
      <td className="px-4 py-3">
        <a href={adminHref("users", user.name)} className="flex items-center gap-3" onClick={(event) => event.stopPropagation()}>
          <Avatar name={user.display_name || user.name} />
          <span className="min-w-0">
            <span className="flex items-center gap-1.5 font-medium text-slate-900">
              <span className="truncate">{user.display_name || user.name}</span>
              {user.is_admin && <Chip tone="violet">Admin</Chip>}
            </span>
            <span className="block truncate text-xs text-slate-500">{user.email || user.name}</span>
          </span>
        </a>
        {/* Small screens: memberships under the name. */}
        <div className="mt-2 flex flex-wrap gap-1 pl-12 md:hidden">
          <ChipList items={user.roles} tone="indigo" empty="No role" />
        </div>
      </td>
      <td className="hidden px-4 py-3 md:table-cell">
        <ChipList items={user.groups} />
      </td>
      <td className="hidden px-4 py-3 md:table-cell">
        <ChipList items={user.roles} tone="indigo" empty="No role" />
      </td>
      <td className="hidden px-4 py-3 md:table-cell">
        {user.is_forbidden ? <Chip tone="red">Disabled</Chip> : user.email_verified ? <Chip tone="emerald">Active</Chip> : <Chip tone="amber">Unverified</Chip>}
      </td>
    </tr>
  );
}

const close = () => navigate(adminHref("users"));

function useOptions(me: AdminMe) {
  const roles = useRoles(me.capabilities.roles.read);
  const groups = useGroups(me.capabilities.groups.read);
  return {
    roleOptions: (roles.data ?? []).map((role) => ({ value: role.name, label: role.display_name || role.name, hint: role.name })),
    groupOptions: (groups.data ?? []).map((group) => ({ value: group.name, label: group.display_name || group.name, hint: group.name })),
  };
}

function NewUserDrawer({ me }: { me: AdminMe }) {
  const save = useSaveUser();
  const { roleOptions, groupOptions } = useOptions(me);
  const [form, setForm] = useState({ display_name: "", name: "", email: "", phone: "", password: "" });
  const [touchedName, setTouchedName] = useState(false);
  const [groups, setGroups] = useState<string[]>([me.default_group]);
  const [roles, setRoles] = useState<string[]>([]);
  const name = touchedName ? form.name : form.email.split("@")[0] ? slugify(form.email.split("@")[0]) : slugify(form.display_name);
  const valid = /^[A-Za-z0-9][A-Za-z0-9_.@-]{0,99}$/.test(name);

  return (
    <Drawer
      title="New user"
      subtitle="They can sign in once they have a password, or with single sign-on."
      onClose={close}
      footer={
        <>
          <button type="button" className={buttonClass} onClick={close}>
            Cancel
          </button>
          <button
            type="button"
            className={primaryButtonClass}
            disabled={!valid || save.isPending}
            onClick={() =>
              save.mutate(
                { ...form, name, groups, roles: me.capabilities.roles.update ? roles : [] },
                { onSuccess: (user) => navigate(adminHref("users", user.name)) },
              )
            }
          >
            {save.isPending ? "Creating…" : "Create user"}
          </button>
        </>
      }
    >
      <div className="space-y-5">
        <ErrorNote error={save.error} />
        <Section title="Profile">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Full name" htmlFor="u-display">
              <input id="u-display" className={inputClass} value={form.display_name} onChange={(event) => setForm({ ...form, display_name: event.target.value })} />
            </Field>
            <Field label="Email" htmlFor="u-email">
              <input id="u-email" type="email" className={inputClass} value={form.email} onChange={(event) => setForm({ ...form, email: event.target.value })} />
            </Field>
            <Field label="Username" htmlFor="u-name" hint="Used to sign in; cannot change later.">
              <input
                id="u-name"
                className={inputClass}
                value={name}
                aria-invalid={!valid && Boolean(name)}
                onChange={(event) => {
                  setTouchedName(true);
                  setForm({ ...form, name: event.target.value });
                }}
              />
            </Field>
            <Field label="Phone" htmlFor="u-phone">
              <input id="u-phone" className={inputClass} placeholder="+256700000000" value={form.phone} onChange={(event) => setForm({ ...form, phone: event.target.value })} />
            </Field>
            <div className="sm:col-span-2">
              <Field label="Password" htmlFor="u-password" hint="Optional. At least 10 characters with a digit. Leave empty for single sign-on or “forgot password”.">
                <input id="u-password" type="password" autoComplete="new-password" className={inputClass} value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} />
              </Field>
            </div>
          </div>
        </Section>
        <Section title="Groups" description={`New users join “${me.default_group}” unless you choose otherwise.`}>
          <MultiPicker label="Groups" options={groupOptions} value={groups} onChange={setGroups} tone="slate" placeholder="Add to a group…" />
        </Section>
        {me.capabilities.roles.update && (
          <Section title="Roles" description="Roles given to the user directly; groups can add more.">
            <MultiPicker label="Roles" options={roleOptions} value={roles} onChange={setRoles} placeholder="Give a role…" />
          </Section>
        )}
      </div>
    </Drawer>
  );
}

function UserDrawer({ me, name }: { me: AdminMe; name: string }) {
  const user = useUser(name);
  const [tab, setTab] = useState<"profile" | "access">("profile");
  return (
    <Drawer
      wide
      title={
        user.data ? (
          <span className="flex items-center gap-3">
            <Avatar name={user.data.display_name || user.data.name} />
            <span className="truncate">{user.data.display_name || user.data.name}</span>
          </span>
        ) : (
          name
        )
      }
      subtitle={user.data && `${user.data.name}${user.data.email ? ` · ${user.data.email}` : ""}`}
      onClose={close}
    >
      {user.isLoading ? (
        <Loading />
      ) : user.error ? (
        <ErrorNote error={user.error} />
      ) : user.data ? (
        <div className="space-y-5">
          <Segmented
            label="View"
            value={tab}
            onChange={setTab}
            options={[
              { value: "profile", label: "Profile & membership" },
              { value: "access", label: "What they can do" },
            ]}
          />
          {tab === "profile" ? <UserProfile key={user.dataUpdatedAt} me={me} user={user.data} /> : <UserAccessView name={name} />}
        </div>
      ) : null}
    </Drawer>
  );
}

function UserProfile({ me, user }: { me: AdminMe; user: AdminUser }) {
  const save = useSaveUser(user.name);
  const remove = useDelete("users");
  const { roleOptions, groupOptions } = useOptions(me);
  const caps = me.capabilities;
  const [form, setForm] = useState({ display_name: user.display_name, email: user.email, phone: user.phone, password: "" });
  const [enabled, setEnabled] = useState(!user.is_forbidden);
  const [groups, setGroups] = useState(user.groups);
  const [roles, setRoles] = useState(user.roles);
  const self = user.name === me.user;

  const body = {
    ...(form.display_name !== user.display_name && { display_name: form.display_name }),
    ...(form.email !== user.email && { email: form.email }),
    ...(form.phone !== user.phone && { phone: form.phone }),
    ...(form.password && { password: form.password }),
    ...(enabled === user.is_forbidden && { is_forbidden: !enabled }),
    ...(groups.join() !== user.groups.join() && { groups }),
    ...(caps.roles.update && roles.join() !== user.roles.join() && { roles }),
  };
  const dirty = Object.keys(body).length > 0;

  return (
    <div className="space-y-5">
      <ErrorNote error={save.error ?? remove.error} />
      {save.isSuccess && !dirty && (
        <p role="status" className="text-sm text-emerald-700">
          Saved.
        </p>
      )}
      <Section title="Profile">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Full name" htmlFor="p-display">
            <input id="p-display" className={inputClass} disabled={!caps.users.update} value={form.display_name} onChange={(event) => setForm({ ...form, display_name: event.target.value })} />
          </Field>
          <Field label="Email" htmlFor="p-email">
            <input id="p-email" type="email" className={inputClass} disabled={!caps.users.update} value={form.email} onChange={(event) => setForm({ ...form, email: event.target.value })} />
          </Field>
          <Field label="Phone" htmlFor="p-phone">
            <input id="p-phone" className={inputClass} disabled={!caps.users.update} value={form.phone} onChange={(event) => setForm({ ...form, phone: event.target.value })} />
          </Field>
          <Field label="New password" htmlFor="p-password" hint="Leave empty to keep the current one.">
            <input id="p-password" type="password" autoComplete="new-password" className={inputClass} disabled={!caps.users.update} value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} />
          </Field>
        </div>
        {caps.users.update && !self && (
          <Toggle checked={enabled} onChange={setEnabled} label="Can sign in" description="Turn off to suspend the account without deleting it." />
        )}
      </Section>
      <Section title="Groups" description="Teams the user belongs to; roles held by a group apply to its members.">
        <MultiPicker label="Groups" options={groupOptions} value={groups} onChange={setGroups} tone="slate" disabled={!caps.users.update} placeholder="Add to a group…" />
      </Section>
      <Section title="Roles" description="Given directly. See “What they can do” for roles that come through groups.">
        <MultiPicker label="Roles" options={roleOptions} value={roles} onChange={setRoles} disabled={!caps.roles.update} placeholder="Give a role…" />
      </Section>
      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-100 pt-4">
        {caps.users.delete && !self && (
          <DeleteButton label="Delete user" pending={remove.isPending} onConfirm={() => remove.mutate(user.name, { onSuccess: close })} />
        )}
        <button type="button" className={primaryButtonClass} disabled={!dirty || save.isPending} onClick={() => save.mutate(body, { onSuccess: () => setForm((f) => ({ ...f, password: "" })) })}>
          {save.isPending ? "Saving…" : "Save changes"}
        </button>
      </div>
    </div>
  );
}

function UserAccessView({ name }: { name: string }) {
  const access = useUserAccess(name);
  if (access.isLoading) return <Loading />;
  if (access.error) return <ErrorNote error={access.error} />;
  if (!access.data) return null;
  const { groups, roles, grants, is_admin } = access.data;
  const tree = groupGrants(grants);
  return (
    <div className="space-y-5">
      {is_admin && (
        <p className="flex items-center gap-2 rounded-md border border-violet-200 bg-violet-50 px-3 py-2 text-sm text-violet-800">
          <Icon d={ICON.shield} /> Administrator: can do everything in this organisation.
        </p>
      )}
      <Section title="Groups">
        {Object.keys(groups).length ? (
          <ul className="flex flex-wrap gap-2">
            {Object.entries(groups).map(([group, chain]) => (
              <li key={group}>
                <a href={adminHref("groups", group)}>
                  <Chip title={chain.length ? `Through ${chain.join(" → ")}` : "Member"}>
                    {group}
                    {chain.length > 0 && <span className="ml-1 text-slate-400">via {chain[chain.length - 1]}</span>}
                  </Chip>
                </a>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-500">In no group.</p>
        )}
      </Section>
      <Section title="Roles">
        {roles.length ? (
          <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
            {roles.map((role) => (
              <li key={role.name} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
                <a href={adminHref("roles", role.name)} className="font-medium text-indigo-700 hover:underline">
                  {role.name}
                </a>
                <span className="text-xs text-slate-500">{role.via.map(viaLabel).join(" · ")}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-500">No role yet.</p>
        )}
      </Section>
      <Section title="Can do" description="Every permission, by resource, with where it comes from. A deny overrides any allow.">
        {tree.length ? (
          <ul className="space-y-2">
            {tree.map((node) => (
              <li key={`${node.resource}:${node.sub ?? ""}`} className="rounded-lg border border-slate-200 p-3">
                <p className="text-sm font-medium text-slate-900">
                  {node.resource}
                  {node.sub && <span className="text-slate-500"> › {node.sub}</span>}
                </p>
                <ul className="mt-2 flex flex-wrap gap-1.5">
                  {node.actions.map((action) => (
                    <li key={`${action.action}:${action.effect}`}>
                      <Chip tone={action.effect === "deny" ? "red" : "emerald"} title={action.sources.join(", ")}>
                        {action.effect === "deny" ? "not " : ""}
                        {action.action}
                      </Chip>
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-500">{is_admin ? "Everything, as an administrator." : "Nothing beyond what every signed-in user can do."}</p>
        )}
      </Section>
    </div>
  );
}
