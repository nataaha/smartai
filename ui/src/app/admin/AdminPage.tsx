/**
 * Administration → Users & access. Casdoor holds the data; these pages present
 * its model — users in groups, roles held by users and groups, permissions held
 * by roles, groups or users — in one place, from whichever side is handy.
 */
import { useAdminMe, useBootstrap, useOverview, type AdminArea } from "../../admin";
import { buttonClass } from "../../forms/context";
import { adminHref, type AdminSection } from "../router";
import { Card, EmptyState, ErrorNote, Icon, ICON, Loading, PageHeader } from "../workspace/ui";
import { GroupsSection } from "./GroupsSection";
import { PermissionsSection } from "./PermissionsSection";
import { ResourcesSection } from "./ResourcesSection";
import { RolesSection } from "./RolesSection";
import { UsersSection } from "./UsersSection";

export const SECTION_INFO: Record<AdminSection, { label: string; icon: string; area?: AdminArea; description: string }> = {
  overview: { label: "Overview", icon: ICON.home, description: "Your organisation at a glance" },
  users: { label: "Users", icon: ICON.users, area: "users", description: "People, their groups and roles" },
  roles: { label: "Roles", icon: ICON.shield, area: "roles", description: "Bundles of permissions people hold" },
  groups: { label: "Groups", icon: ICON.group, area: "groups", description: "Teams, wards, labs and mailing lists" },
  permissions: { label: "Permissions", icon: ICON.key, area: "permissions", description: "Who may do what, on what" },
  resources: { label: "Resources", icon: ICON.cube, area: "permissions", description: "Forms, integrations and platform areas" },
};

function Tabs({ section, visible }: { section: AdminSection; visible: AdminSection[] }) {
  return (
    <nav aria-label="Users and access" className="-mx-1 mb-6 flex gap-1 overflow-x-auto border-b border-slate-200 px-1">
      {visible.map((name) => {
        const active = name === section;
        return (
          <a
            key={name}
            href={adminHref(name)}
            aria-current={active ? "page" : undefined}
            className={`-mb-px flex shrink-0 items-center gap-2 border-b-2 px-3 py-2.5 text-sm font-medium transition ${
              active ? "border-indigo-600 text-indigo-700" : "border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-800"
            }`}
          >
            <Icon d={SECTION_INFO[name].icon} className="size-4" />
            {SECTION_INFO[name].label}
          </a>
        );
      })}
    </nav>
  );
}

function StatCard({ label, value, href, hint, warn }: { label: string; value?: number; href: string; hint: string; warn?: boolean }) {
  return (
    <a href={href} className="group rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-indigo-200 hover:shadow-md">
      <p className="text-sm text-slate-500">{label}</p>
      <p className={`mt-1 text-3xl font-semibold tracking-tight ${warn ? "text-amber-600" : "text-slate-900"}`}>{value ?? "–"}</p>
      <p className="mt-2 text-xs text-slate-500 group-hover:text-indigo-600">{hint} →</p>
    </a>
  );
}

/** The model in one picture: who gets what, through what. */
function ModelDiagram() {
  const step = (icon: string, title: string, text: string) => (
    <div className="flex-1 rounded-lg border border-slate-200 bg-white p-3">
      <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
        <Icon d={icon} className="size-4 text-indigo-500" />
        {title}
      </div>
      <p className="mt-1 text-xs text-slate-500">{text}</p>
    </div>
  );
  const arrow = <Icon d={ICON.chevron} className="hidden size-5 shrink-0 self-center text-slate-300 sm:block" />;
  return (
    <div className="flex flex-col gap-2 sm:flex-row">
      {step(ICON.users, "User", "Belongs to one or more groups — the default group otherwise.")}
      {arrow}
      {step(ICON.group, "Group", "A team: a ward, a lab section, the people who get the weekly report.")}
      {arrow}
      {step(ICON.shield, "Role", "Held by users or whole groups; can include other roles.")}
      {arrow}
      {step(ICON.key, "Permission", "Actions on resources: moh:smartai:lab-request:lab-result:approve")}
    </div>
  );
}

function OverviewSection() {
  const me = useAdminMe();
  const overview = useOverview(Boolean(me.data?.capabilities.any));
  const bootstrap = useBootstrap();
  const data = overview.data;
  return (
    <div className="space-y-6">
      <ErrorNote error={overview.error} />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Users" value={data?.users} href={adminHref("users")} hint={data?.disabled_users ? `${data.disabled_users} disabled` : "Manage people"} />
        <StatCard label="Without a role" value={data?.users_without_role} href={adminHref("users")} hint="Give them access" warn={Boolean(data?.users_without_role)} />
        <StatCard label="Roles" value={data?.roles} href={adminHref("roles")} hint="Bundles of permissions" />
        <StatCard label="Groups" value={data?.groups} href={adminHref("groups")} hint="Teams and mailing lists" />
      </div>
      <Card className="space-y-4 p-5">
        <div>
          <h2 className="text-base font-semibold text-slate-900">How access works</h2>
          <p className="mt-1 text-sm text-slate-600">
            Give people a role, or put them in a group that holds one. Every new form and connection gets its own roles (viewer, data entry, reviewer,
            approver, manager), a team group and permissions, ready to assign.
          </p>
        </div>
        <ModelDiagram />
      </Card>
      {me.data?.is_admin && (
        <Card className="flex flex-wrap items-center justify-between gap-4 p-5">
          <div className="max-w-xl">
            <h2 className="text-base font-semibold text-slate-900">Organisation defaults</h2>
            <p className="mt-1 text-sm text-slate-600">
              Creates what is missing: the <strong>{me.data.default_group}</strong> group new users join, administrator, user-administrator, form designer
              and integration roles, and a <em>report recipients</em> group. Nothing existing is changed.
            </p>
            {bootstrap.data && (
              <p className="mt-2 text-sm text-emerald-700" role="status">
                {bootstrap.data.created.length ? `Created ${bootstrap.data.created.length}: ${bootstrap.data.created.join(", ")}` : "Everything was already set up."}
              </p>
            )}
            <ErrorNote error={bootstrap.error} />
          </div>
          <button type="button" className={buttonClass} disabled={bootstrap.isPending} onClick={() => bootstrap.mutate()}>
            <Icon d={ICON.sparkle} /> {bootstrap.isPending ? "Setting up…" : "Set up defaults"}
          </button>
        </Card>
      )}
    </div>
  );
}

export function AdminPage({ section, item }: { section: AdminSection; item?: string }) {
  const me = useAdminMe();
  if (me.isLoading) return <Loading />;
  if (me.error) return <ErrorNote error={me.error} />;
  const caps = me.data?.capabilities;
  if (!me.data || !caps?.any) {
    return (
      <EmptyState title="You can't manage users here">
        Ask an administrator for a role such as <code>user-admin</code>, or a permission on <code>{me.data?.organization ?? "org"}:{me.data?.application ?? "smartai"}:users</code>.
      </EmptyState>
    );
  }
  const visible = (Object.keys(SECTION_INFO) as AdminSection[]).filter((name) => {
    const area = SECTION_INFO[name].area;
    return !area || caps[area].read;
  });
  const shown = visible.includes(section) ? section : "overview";
  return (
    <div>
      <PageHeader
        eyebrow={
          <span className="inline-flex items-center gap-1.5">
            <Icon d={ICON.settings} className="size-3.5" /> Administration
          </span>
        }
        title="Users & access"
        description={
          <>
            {SECTION_INFO[shown].description} in <strong>{me.data.organization}</strong>.
            {!me.data.available && " Casdoor could not be reached; some information may be missing."}
          </>
        }
      />
      <Tabs section={shown} visible={visible} />
      {shown === "overview" && <OverviewSection />}
      {shown === "users" && <UsersSection me={me.data} item={item} />}
      {shown === "roles" && <RolesSection me={me.data} item={item} />}
      {shown === "groups" && <GroupsSection me={me.data} item={item} />}
      {shown === "permissions" && <PermissionsSection me={me.data} item={item} />}
      {shown === "resources" && <ResourcesSection me={me.data} />}
    </div>
  );
}
