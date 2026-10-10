/** Groups: teams (a ward, a lab section, report recipients). Members get the group's roles; groups nest. */
import { useMemo, useState } from "react";
import { slugify, useDelete, useGroups, useRoles, useSaveGroup, useUsers, type AdminMe, type Group } from "../../admin";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { adminHref, navigate } from "../router";
import { Card, EmptyState, ErrorNote, Icon, ICON, Loading } from "../workspace/ui";
import { Avatar, Chip, ChipList, DeleteButton, Drawer, Field, MultiPicker, plural, SearchBox, Section } from "./parts";

type Node = { group: Group; depth: number };

/** Groups in tree order: each parent followed by its sub-groups. */
function flatten(groups: Group[]): Node[] {
  const children = new Map<string | null, Group[]>();
  const names = new Set(groups.map((g) => g.name));
  for (const group of groups) {
    const parent = group.parent && names.has(group.parent) ? group.parent : null;
    children.set(parent, [...(children.get(parent) ?? []), group]);
  }
  const out: Node[] = [];
  const walk = (parent: string | null, depth: number) => {
    for (const group of (children.get(parent) ?? []).sort((a, b) => (a.display_name || a.name).localeCompare(b.display_name || b.name))) {
      out.push({ group, depth });
      walk(group.name, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

export function GroupsSection({ me, item }: { me: AdminMe; item?: string }) {
  const groups = useGroups();
  const [filter, setFilter] = useState("");
  const caps = me.capabilities.groups;
  const nodes = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const all = flatten(groups.data ?? []);
    return needle ? all.filter(({ group }) => [group.name, group.display_name].some((text) => text.toLowerCase().includes(needle))) : all;
  }, [groups.data, filter]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <SearchBox value={filter} onChange={setFilter} placeholder="Find a group" />
        {caps.write && (
          <a href={adminHref("groups", "new")} className={`${primaryButtonClass} ml-auto`}>
            <Icon d={ICON.plus} /> New group
          </a>
        )}
      </div>
      <ErrorNote error={groups.error} />
      {groups.isLoading ? (
        <Loading />
      ) : !nodes.length ? (
        <EmptyState title={filter ? "No group matches" : "No groups yet"}>Groups gather people who work together, like a ward or a lab section.</EmptyState>
      ) : (
        <Card className="divide-y divide-slate-100">
          {nodes.map(({ group, depth }) => (
            <a key={group.name} href={adminHref("groups", group.name)} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 hover:bg-slate-50">
              <span className="flex min-w-0 flex-1 items-center gap-2" style={{ paddingLeft: `${depth * 1.25}rem` }}>
                {depth > 0 && <span className="text-slate-300">└</span>}
                <Icon d={ICON.group} className="size-4 shrink-0 text-slate-400" />
                <span className="min-w-0">
                  <span className="block truncate font-medium text-slate-900">{group.display_name || group.name}</span>
                  <code className="block truncate text-xs text-slate-500">{group.name}</code>
                </span>
                {group.generated && <Chip>auto</Chip>}
              </span>
              <span className="text-xs text-slate-500">{plural(group.members.length, "member")}</span>
              <span className="w-full sm:w-64">
                <ChipList items={group.roles} tone="indigo" empty="No role" max={2} />
              </span>
            </a>
          ))}
        </Card>
      )}
      {item === "new" && caps.write && <GroupEditor me={me} groups={groups.data ?? []} />}
      {item && item !== "new" && groups.data && <GroupDrawer me={me} name={item} groups={groups.data} />}
    </div>
  );
}

const close = () => navigate(adminHref("groups"));

function GroupDrawer({ me, name, groups }: { me: AdminMe; name: string; groups: Group[] }) {
  const group = groups.find((g) => g.name === name);
  if (!group) {
    return (
      <Drawer title={name} onClose={close}>
        <ErrorNote error={new Error(`Group ${name} was not found.`)} />
      </Drawer>
    );
  }
  return <GroupEditor key={group.name} me={me} group={group} groups={groups} />;
}

function GroupEditor({ me, group, groups }: { me: AdminMe; group?: Group; groups: Group[] }) {
  const caps = me.capabilities;
  const save = useSaveGroup(group?.name);
  const remove = useDelete("groups");
  const users = useUsers({ limit: 500 }, caps.users.read);
  const roles = useRoles(caps.roles.read);
  const [displayName, setDisplayName] = useState(group?.display_name ?? "");
  const [nameText, setNameText] = useState("");
  const [parent, setParent] = useState(group?.parent ?? "");
  const [members, setMembers] = useState(group?.members ?? []);
  const [held, setHeld] = useState(group?.roles ?? []);
  const name = group?.name ?? (nameText || slugify(displayName));
  const editable = group ? caps.groups.update : caps.groups.write;
  const people = new Map((users.data?.items ?? []).map((user) => [user.name, user]));
  // A group cannot move under itself or one of its own sub-groups.
  const descendants = useMemo(() => {
    const out = new Set<string>(group ? [group.name] : []);
    let grew = true;
    while (grew) {
      grew = false;
      for (const g of groups) {
        if (g.parent && out.has(g.parent) && !out.has(g.name)) {
          out.add(g.name);
          grew = true;
        }
      }
    }
    return out;
  }, [groups, group]);

  const submit = () => {
    const body = {
      display_name: displayName,
      ...(parent ? { parent } : group?.parent ? { clear_parent: true } : {}),
      ...(caps.users.update && { members }),
      ...(caps.roles.update && { roles: held }),
    };
    save.mutate(group ? body : { ...body, name }, { onSuccess: (saved) => !group && navigate(adminHref("groups", saved.name)) });
  };

  return (
    <Drawer
      wide
      title={group ? group.display_name || group.name : "New group"}
      subtitle={group ? <code>{group.name}</code> : "For example a ward, a lab section, or the people who get the weekly report."}
      onClose={close}
      footer={
        <>
          {group && caps.groups.delete && <DeleteButton label="Delete group" pending={remove.isPending} onConfirm={() => remove.mutate(group.name, { onSuccess: close })} />}
          <button type="button" className={buttonClass} onClick={close}>
            Close
          </button>
          {editable && (
            <button type="button" className={primaryButtonClass} disabled={save.isPending || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(name)} onClick={submit}>
              {save.isPending ? "Saving…" : group ? "Save changes" : "Create group"}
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
            <Field label="Name" htmlFor="g-display">
              <input id="g-display" className={inputClass} disabled={!editable} value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="e.g. Maternity ward" />
            </Field>
            <Field label="Identifier" htmlFor="g-name" hint={group ? "Fixed once created." : undefined}>
              <input id="g-name" className={inputClass} disabled={Boolean(group)} value={name} onChange={(event) => setNameText(event.target.value)} />
            </Field>
            <Field label="Inside" htmlFor="g-parent" hint="Members of a sub-group also count as members of the groups above it.">
              <select id="g-parent" className={inputClass} disabled={!editable} value={parent} onChange={(event) => setParent(event.target.value)}>
                <option value="">— Top level —</option>
                {groups
                  .filter((g) => !descendants.has(g.name))
                  .map((g) => (
                    <option key={g.name} value={g.name}>
                      {g.display_name || g.name}
                    </option>
                  ))}
              </select>
            </Field>
          </div>
        </Section>
        <Section title="Roles" description="Every member holds these roles.">
          <MultiPicker
            label="Roles"
            disabled={!editable || !caps.roles.update}
            value={held}
            onChange={setHeld}
            placeholder="Give the group a role…"
            options={(roles.data ?? []).map((role) => ({ value: role.name, label: role.display_name || role.name, hint: role.name }))}
          />
        </Section>
        <Section title={`Members (${members.length})`}>
          <MultiPicker
            label="Members"
            tone="slate"
            disabled={!editable || !caps.users.update}
            value={members}
            onChange={setMembers}
            placeholder="Add people…"
            options={(users.data?.items ?? []).map((user) => ({ value: user.name, label: user.display_name || user.name, hint: user.email || user.name }))}
          />
          {members.length > 0 && (
            <ul className="grid gap-2 sm:grid-cols-2">
              {members.map((member) => {
                const user = people.get(member);
                return (
                  <li key={member}>
                    <a href={adminHref("users", member)} className="flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 hover:bg-slate-50">
                      <Avatar name={user?.display_name || member} size="size-7" />
                      <span className="min-w-0">
                        <span className="block truncate text-sm text-slate-900">{user?.display_name || member}</span>
                        <span className="block truncate text-xs text-slate-500">{user?.email || member}</span>
                      </span>
                    </a>
                  </li>
                );
              })}
            </ul>
          )}
        </Section>
        {group && group.permissions.length > 0 && (
          <Section title="Permissions given to the group itself">
            <ChipList items={group.permissions} tone="emerald" max={20} />
          </Section>
        )}
      </div>
    </Drawer>
  );
}
