/**
 * The signed-in workspace: a sidebar that puts every form one click away.
 *
 *   Overview · Inbox (n) · My submissions        — work, across forms
 *   Forms, grouped by category, with a count of   — each form the organisation
 *   what waits for the user on each                 can use
 *   Design: form builder, new form                — designers only
 *   Dashboards: Superset dashboards, BI setup     — `dashboards:<slug>:read` / `dashboards:design`
 *   Integrations: connections (HTTP, DHIS2, …)    — `workflow:view` (Casdoor)
 *   Administration: users & access                 — user/role/group/permission rights
 *
 * Sections fold (remembered per browser); long form lists fold by category.
 * Ctrl/⌘ K opens a quick switcher over all of it.
 * Everything in it comes from the API, filtered for the caller: the forms their
 * organisation shares, and what their Casdoor roles and groups allow.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useAdminMe } from "../../admin";
import { logout } from "../../auth/api";
import { useBiMe, useDashboards } from "../../bi";
import { displayName, useSession } from "../../auth/session";
import { CONNECTION_TYPE_LABELS, useConnectionsMe, type ConnectionType } from "../../connections";
import { useForms, useInbox, useMe, type FormSummary } from "../../forms";
import { useSiteMe } from "../../site";
import { Brand } from "../landing/Landing";
import { SECTION_INFO } from "../admin/AdminPage";
import {
  ADMIN_SECTIONS,
  adminHref,
  siteSettingsHref,
  biSetupHref,
  builderHref,
  connectionEditHref,
  connectionsHref,
  dashboardHref,
  designHref,
  formDetailHref,
  formsHref,
  inboxHref,
  navigate,
  overviewHref,
  submissionsHref,
  type Route,
} from "../router";
import { QuickSwitcher, useQuickSwitcherHotkey, type SwitchItem } from "./QuickSwitcher";
import { CountBadge, Icon, ICON } from "./ui";

/** A boolean kept in localStorage (folded sections); falls back to memory when storage is unavailable. */
function usePersisted(key: string, initial: boolean): [boolean, (value: boolean) => void] {
  const [value, setValue] = useState(() => {
    try {
      const stored = localStorage.getItem(`smartai.nav.${key}`);
      return stored === null ? initial : stored === "1";
    } catch {
      return initial;
    }
  });
  const set = (next: boolean) => {
    setValue(next);
    try {
      localStorage.setItem(`smartai.nav.${key}`, next ? "1" : "0");
    } catch {
      // private mode: keep it for this page only
    }
  };
  return [value, set];
}

/** Which sidebar entry a route belongs to. */
function activeKey(route: Route): string {
  switch (route.page) {
    case "overview":
      return "overview";
    case "inbox":
      return "inbox";
    case "submissions":
      return "submissions";
    case "catalog":
      return "catalog";
    case "form-detail":
    case "form":
      return `form:${route.formId}`;
    case "design":
      return "design";
    case "builder":
      return route.formId ? "design" : "design:new";
    case "connections":
    case "connection":
      return "connections";
    case "connection-editor":
      return route.connectionId ? "connections" : `connections:new:${route.connectionType ?? "http"}`;
    case "admin":
      return `admin:${route.section}`;
    case "site-settings":
      return "site-settings";
    case "dashboards":
      return `dashboard:${route.slug ?? ""}`;
    case "bi-setup":
      return "bi-setup";
    default:
      return "";
  }
}

function NavLink({ href, icon, label, active, badge, small }: { href: string; icon: string; label: string; active: boolean; badge?: number; small?: boolean }) {
  return (
    <a
      href={href}
      aria-current={active ? "page" : undefined}
      className={`flex items-center gap-3 rounded-lg px-3 text-sm transition ${small ? "py-1.5" : "py-2 font-medium"} ${
        active ? "bg-indigo-50 font-medium text-indigo-700" : "text-slate-700 hover:bg-slate-100 hover:text-slate-900"
      }`}
    >
      <Icon d={icon} className={`${small ? "size-4" : "size-4.5"} shrink-0 ${active ? "text-indigo-600" : "text-slate-400"}`} />
      <span className="truncate">{label}</span>
      <CountBadge count={badge} />
    </a>
  );
}

/** A sidebar section whose items fold away; the choice is remembered. */
function NavSection({ id, title, action, children, defaultOpen = true }: { id: string; title: string; action?: ReactNode; children: ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = usePersisted(id, defaultOpen);
  return (
    <section className="mt-5">
      <div className="mb-1 flex items-center justify-between px-3">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="group -ml-1 flex items-center gap-1 rounded px-1 text-[11px] font-semibold tracking-wider text-slate-400 uppercase hover:text-slate-700"
        >
          <Icon d={ICON.chevron} className={`size-3 transition ${open ? "rotate-90" : ""}`} />
          {title}
        </button>
        {action}
      </div>
      {open && children}
    </section>
  );
}

/** A nested list under a link (New connection ▸ HTTP, DHIS2, …). */
function NavGroup({ icon, label, active, children, defaultOpen }: { icon: string; label: string; active: boolean; children: ReactNode; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className={`flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition ${
          active ? "text-indigo-700" : "text-slate-700 hover:bg-slate-100 hover:text-slate-900"
        }`}
      >
        <Icon d={icon} className={`size-4.5 shrink-0 ${active ? "text-indigo-600" : "text-slate-400"}`} />
        <span className="truncate">{label}</span>
        <Icon d={ICON.chevronDown} className={`ml-auto size-4 text-slate-400 transition ${open ? "rotate-180" : ""}`} />
      </button>
      {open && <div className="mt-0.5 ml-5 space-y-0.5 border-l border-slate-200 pl-2">{children}</div>}
    </div>
  );
}

const categoryLabel = (category?: string | null) =>
  category ? category.replace(/[-_]/g, " ").replace(/^\w/, (c) => c.toUpperCase()) : "General";

function FormsNav({ forms, active, pending }: { forms: FormSummary[]; active: string; pending: Map<string, number> }) {
  const [filter, setFilter] = useState("");
  const groups = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const visible = forms.filter(
      (form) => !needle || [form.name, form.category ?? "", ...form.tags].some((text) => text.toLowerCase().includes(needle)),
    );
    const byCategory = new Map<string, FormSummary[]>();
    for (const form of [...visible].sort((a, b) => a.name.localeCompare(b.name))) {
      const key = categoryLabel(form.category);
      byCategory.set(key, [...(byCategory.get(key) ?? []), form]);
    }
    return [...byCategory.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [forms, filter]);

  return (
    <div>
      {forms.length > 6 && (
        <label className="relative mx-3 mb-2 block">
          <span className="sr-only">Filter forms</span>
          <Icon d={ICON.search} className="pointer-events-none absolute top-2 left-2.5 size-4 text-slate-400" />
          <input
            type="search"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder="Find a form"
            className="w-full rounded-md border border-slate-200 bg-white py-1.5 pr-2 pl-8 text-sm placeholder:text-slate-400 focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
          />
        </label>
      )}
      {groups.length === 0 && <p className="px-3 py-1 text-sm text-slate-500">{filter ? "No match." : "No forms yet."}</p>}
      {groups.map(([category, items]) => (
        <CategoryGroup
          key={category}
          category={category}
          count={items.length}
          pending={items.reduce((sum, form) => sum + (pending.get(form.id) ?? 0), 0)}
          single={groups.length === 1}
          // Few categories: all open. Many: only the one holding the open form (and any while filtering).
          initiallyOpen={groups.length <= 3 || items.some((form) => active === `form:${form.id}`)}
          forceOpen={Boolean(filter.trim())}
        >
            {items.map((form) => {
              const key = `form:${form.id}`;
              const isActive = active === key;
              return (
                <li key={form.id}>
                  <a
                    href={formDetailHref(form.id)}
                    aria-current={isActive ? "page" : undefined}
                    className={`flex items-center gap-2 rounded-md px-3 py-1.5 text-sm ${
                      isActive ? "bg-indigo-50 font-medium text-indigo-700" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                    }`}
                  >
                    <span className="truncate">{form.name}</span>
                    {!form.publishedVersion && (
                      <span className="rounded bg-amber-100 px-1 text-[10px] font-semibold text-amber-800 uppercase">Draft</span>
                    )}
                    <CountBadge count={pending.get(form.id)} />
                  </a>
                </li>
              );
            })}
        </CategoryGroup>
      ))}
    </div>
  );
}

function CategoryGroup({
  category,
  count,
  pending,
  single,
  initiallyOpen,
  forceOpen,
  children,
}: {
  category: string;
  count: number;
  pending: number;
  single: boolean;
  initiallyOpen: boolean;
  forceOpen: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(initiallyOpen);
  if (single) return <ul>{children}</ul>;
  const shown = open || forceOpen;
  return (
    <div>
      <button
        type="button"
        aria-expanded={shown}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-1 px-3 py-1 text-xs font-medium text-slate-500 hover:text-slate-700"
      >
        <Icon d={ICON.chevron} className={`size-3 transition ${shown ? "rotate-90" : ""}`} />
        <span className="truncate">{category}</span>
        <span className="text-slate-400">{count}</span>
        {!shown && <CountBadge count={pending} />}
      </button>
      {shown && <ul className="ml-3 border-l border-slate-200 pl-2">{children}</ul>}
    </div>
  );
}

function UserCard() {
  const session = useSession();
  const me = useMe();
  const queryClient = useQueryClient();
  const name = me.data?.user.name ?? (session ? displayName(session.claims) : "");
  const organization = me.data?.user.organization;
  const roles = me.data?.user.roles ?? [];
  return (
    <div className="border-t border-slate-200 p-3">
      <div className="flex items-center gap-3 rounded-lg p-2">
        <span className="grid size-9 shrink-0 place-items-center rounded-full bg-gradient-to-br from-indigo-500 to-emerald-400 text-xs font-semibold text-white uppercase" aria-hidden="true">
          {name.slice(0, 2)}
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-slate-900">{name}</p>
          <p className="truncate text-xs text-slate-500" title={roles.join(", ")}>
            {roles.length ? roles.join(" · ") : organization ? "Member" : ""}
          </p>
        </div>
        <button
          type="button"
          title="Sign out"
          aria-label="Sign out"
          className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          onClick={async () => {
            await logout();
            queryClient.clear();
            navigate("#/");
          }}
        >
          <Icon d={ICON.logout} />
        </button>
      </div>
    </div>
  );
}

const NEW_CONNECTION_TYPES: ConnectionType[] = ["http", "dhis2", "fhir", "hl7v2"];

function Sidebar({ route, onSwitch }: { route: Route; onSwitch: () => void }) {
  const me = useMe();
  const forms = useForms();
  const inbox = useInbox();
  const active = activeKey(route);
  const canDesign = me.data?.capabilities.design ?? false;
  const connections = useConnectionsMe().data?.capabilities;
  const bi = useBiMe().data?.capabilities;
  const dashboards = useDashboards(false, Boolean(bi?.view)).data ?? [];
  const admin = useAdminMe().data;
  const canEditSite = useSiteMe().data?.can_edit ?? false;
  const organization = me.data?.user.organization;

  const pending = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of inbox.data?.items ?? []) counts.set(item.instance.formId, (counts.get(item.instance.formId) ?? 0) + 1);
    return counts;
  }, [inbox.data]);

  // People see the forms they can use; designers also their drafts (under Design).
  const usable = (forms.data ?? []).filter((form) => form.publishedVersion || form.canDesign);
  const adminSections = ADMIN_SECTIONS.filter((section) => {
    const area = SECTION_INFO[section].area;
    return admin?.capabilities.any && (!area || admin.capabilities[area].read);
  });

  return (
    <div className="flex h-full flex-col bg-white">
      <div className="flex items-center justify-between gap-2 px-5 pt-5 pb-3">
        <Brand />
      </div>
      {organization && (
        <div className="mx-4 mb-2 flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
          <Icon d={ICON.building} className="size-4 text-slate-400" />
          <span className="truncate">
            <span className="text-slate-400">Organisation </span>
            <span className="font-medium text-slate-800">{organization}</span>
          </span>
        </div>
      )}
      <button
        type="button"
        onClick={onSwitch}
        className="mx-4 mb-1 flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-500 hover:border-indigo-200 hover:text-slate-800"
      >
        <Icon d={ICON.search} className="size-4" />
        Go to…
        <kbd className="ml-auto rounded border border-slate-200 bg-slate-50 px-1.5 text-[10px] text-slate-400">Ctrl K</kbd>
      </button>

      <nav aria-label="Workspace" className="flex-1 overflow-y-auto px-2 pb-4">
        <div className="mt-3 space-y-0.5">
          <NavLink href={overviewHref} icon={ICON.home} label="Overview" active={active === "overview"} />
          <NavLink href={inboxHref} icon={ICON.inbox} label="Inbox" active={active === "inbox"} badge={inbox.data?.total} />
          <NavLink href={submissionsHref} icon={ICON.sent} label="My submissions" active={active === "submissions"} />
        </div>

        <NavSection
          id="forms"
          title="Forms"
          action={
            <a href={formsHref} className={`text-xs font-medium ${active === "catalog" ? "text-indigo-700" : "text-slate-400 hover:text-slate-700"}`}>
              All
            </a>
          }
        >
          {forms.isLoading ? <p className="px-3 text-sm text-slate-400">Loading…</p> : <FormsNav forms={usable} active={active} pending={pending} />}
        </NavSection>

        {canDesign && (
          <NavSection id="design" title="Design">
            <div className="space-y-0.5">
              <NavLink href={designHref} icon={ICON.design} label="Form builder" active={active === "design"} />
              <NavLink href={builderHref()} icon={ICON.plus} label="New form" active={active === "design:new"} />
            </div>
          </NavSection>
        )}

        {(bi?.view || bi?.superset) && (
          <NavSection id="dashboards" title="Dashboards">
            <div className="space-y-0.5">
              {dashboards.map((dashboard, index) => (
                <NavLink
                  key={dashboard.slug}
                  href={dashboardHref(dashboard.slug)}
                  icon={ICON.chart}
                  label={dashboard.title}
                  active={active === `dashboard:${dashboard.slug}` || (index === 0 && active === "dashboard:")}
                />
              ))}
              {(bi.design || bi.superset) && <NavLink href={biSetupHref()} icon={ICON.settings} label="BI setup" active={active === "bi-setup"} />}
            </div>
          </NavSection>
        )}

        {connections?.view && (
          <NavSection id="integrations" title="Integrations">
            <div className="space-y-0.5">
              <NavLink href={connectionsHref} icon={ICON.connection} label="Connections" active={active === "connections"} />
              {connections.create && (
                <NavGroup icon={ICON.plus} label="New connection" active={active.startsWith("connections:new")} defaultOpen={active.startsWith("connections:new")}>
                  {NEW_CONNECTION_TYPES.map((type) => (
                    <NavLink
                      key={type}
                      small
                      href={connectionEditHref(undefined, type)}
                      icon={ICON.connection}
                      label={CONNECTION_TYPE_LABELS[type]}
                      active={active === `connections:new:${type}`}
                    />
                  ))}
                </NavGroup>
              )}
            </div>
          </NavSection>
        )}

        {(adminSections.length > 0 || canEditSite) && (
          <NavSection id="administration" title="Administration">
            <div className="space-y-0.5">
              {canEditSite && <NavLink href={siteSettingsHref} icon={ICON.settings} label="Platform settings" active={active === "site-settings"} />}
              {adminSections.length > 0 && (
                <NavGroup icon={ICON.users} label="Users & access" active={active.startsWith("admin:")} defaultOpen={active.startsWith("admin:")}>
                  {adminSections.map((section) => (
                    <NavLink
                      key={section}
                      small
                      href={adminHref(section)}
                      icon={SECTION_INFO[section].icon}
                      label={SECTION_INFO[section].label}
                      active={active === `admin:${section}`}
                    />
                  ))}
                </NavGroup>
              )}
            </div>
          </NavSection>
        )}
      </nav>
      <UserCard />
    </div>
  );
}

/** Everything the quick switcher can jump to, filtered like the sidebar. */
function useSwitchItems(): SwitchItem[] {
  const me = useMe();
  const forms = useForms();
  const connections = useConnectionsMe().data?.capabilities;
  const bi = useBiMe().data?.capabilities;
  const dashboards = useDashboards(false, Boolean(bi?.view)).data;
  const admin = useAdminMe().data;
  const canEditSite = useSiteMe().data?.can_edit ?? false;
  return useMemo(() => {
    const items: SwitchItem[] = [
      { id: "overview", label: "Overview", href: overviewHref, group: "Workspace", icon: ICON.home },
      { id: "inbox", label: "Inbox", href: inboxHref, group: "Workspace", icon: ICON.inbox },
      { id: "submissions", label: "My submissions", href: submissionsHref, group: "Workspace", icon: ICON.sent },
      { id: "catalog", label: "All forms", href: formsHref, group: "Workspace", icon: ICON.forms },
    ];
    for (const form of forms.data ?? []) {
      if (!form.publishedVersion && !form.canDesign) continue;
      items.push({ id: `form:${form.id}`, label: form.name, href: formDetailHref(form.id), group: "Forms", hint: categoryLabel(form.category), icon: ICON.forms });
    }
    if (me.data?.capabilities.design) {
      items.push({ id: "design", label: "Form builder", href: designHref, group: "Design", icon: ICON.design });
      items.push({ id: "design:new", label: "New form", href: builderHref(), group: "Design", icon: ICON.plus });
    }
    for (const dashboard of dashboards ?? []) {
      items.push({ id: `dashboard:${dashboard.slug}`, label: dashboard.title, href: dashboardHref(dashboard.slug), group: "Dashboards", icon: ICON.chart });
    }
    if (bi?.design || bi?.superset) items.push({ id: "bi-setup", label: "BI setup", href: biSetupHref(), group: "Dashboards", icon: ICON.settings });
    if (connections?.view) {
      items.push({ id: "connections", label: "Connections", href: connectionsHref, group: "Integrations", icon: ICON.connection });
      if (connections.create) {
        for (const type of NEW_CONNECTION_TYPES) {
          items.push({ id: `connections:new:${type}`, label: `New ${CONNECTION_TYPE_LABELS[type]} connection`, href: connectionEditHref(undefined, type), group: "Integrations", icon: ICON.plus });
        }
      }
    }
    if (admin?.capabilities.any) {
      for (const section of ADMIN_SECTIONS) {
        const area = SECTION_INFO[section].area;
        if (area && !admin.capabilities[area].read) continue;
        items.push({ id: `admin:${section}`, label: SECTION_INFO[section].label, href: adminHref(section), group: "Users & access", icon: SECTION_INFO[section].icon });
      }
      if (admin.capabilities.users.write) items.push({ id: "admin:new-user", label: "New user", href: adminHref("users", "new"), group: "Users & access", icon: ICON.plus });
      if (admin.capabilities.roles.write) items.push({ id: "admin:new-role", label: "New role", href: adminHref("roles", "new"), group: "Users & access", icon: ICON.plus });
    }
    if (canEditSite) items.push({ id: "site-settings", label: "Platform settings", href: siteSettingsHref, group: "Administration", icon: ICON.settings });
    return items;
  }, [me.data, forms.data, connections, bi, dashboards, admin, canEditSite]);
}

export function Shell({ route, children }: { route: Route; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [switching, setSwitching] = useState(false);
  const switchItems = useSwitchItems();
  const openSwitcher = useCallback(() => {
    setOpen(false);
    setSwitching(true);
  }, []);
  useQuickSwitcherHotkey(openSwitcher);
  const waiting = useInbox().data?.total ?? 0;
  // Close the drawer whenever the user navigates.
  useEffect(() => {
    const close = () => setOpen(false);
    window.addEventListener("hashchange", close);
    return () => window.removeEventListener("hashchange", close);
  }, []);

  return (
    <div className="min-h-screen bg-slate-50">
      {/* Desktop: fixed sidebar */}
      <aside className="fixed inset-y-0 left-0 hidden w-72 border-r border-slate-200 lg:block">
        <Sidebar route={route} onSwitch={openSwitcher} />
      </aside>

      {/* Mobile: top bar and drawer */}
      <header className="sticky top-0 z-20 flex items-center justify-between border-b border-slate-200 bg-white/90 px-4 py-3 backdrop-blur lg:hidden">
        <Brand />
        <button
          type="button"
          aria-label={waiting ? `Open navigation (${waiting} waiting for you)` : "Open navigation"}
          aria-expanded={open}
          onClick={() => setOpen(true)}
          className="relative rounded-md p-2 text-slate-600 hover:bg-slate-100"
        >
          <Icon d={ICON.menu} className="size-5" />
          {waiting > 0 && <span className="absolute top-1 right-1 size-2.5 rounded-full bg-indigo-600 ring-2 ring-white" aria-hidden="true" />}
        </button>
      </header>
      {open && (
        <div className="fixed inset-0 z-30 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <button type="button" aria-label="Close navigation" className="absolute inset-0 bg-slate-900/40" onClick={() => setOpen(false)} />
          <div className="absolute inset-y-0 left-0 w-80 max-w-[85vw] shadow-xl">
            <button type="button" aria-label="Close navigation" onClick={() => setOpen(false)} className="absolute top-4 right-3 z-10 rounded-md p-1.5 text-slate-500 hover:bg-slate-100">
              <Icon d={ICON.close} className="size-5" />
            </button>
            <Sidebar route={route} onSwitch={openSwitcher} />
          </div>
        </div>
      )}

      {switching && <QuickSwitcher items={switchItems} onClose={() => setSwitching(false)} />}

      <main className="lg:pl-72">
        <div className="mx-auto max-w-6xl px-4 py-6 sm:px-6 lg:py-8">{children}</div>
      </main>
    </div>
  );
}
