import { useSyncExternalStore } from "react";
import type { ConnectionType } from "../connections";

export type Route =
  | { page: "home" }
  | { page: "login"; returnTo?: string }
  | { page: "register" }
  | { page: "overview" }
  | { page: "inbox" }
  | { page: "submissions" }
  | { page: "catalog" }
  | { page: "form-detail"; formId: string }
  | { page: "form"; formId: string; instanceId?: string; parentId?: string }
  | { page: "design" }
  | { page: "builder"; formId?: string; template?: string; tab?: string; parentOf?: string }
  | { page: "connections" }
  | { page: "connection"; connectionId: string }
  | { page: "connection-editor"; connectionId?: string; connectionType?: ConnectionType }
  | { page: "admin"; section: AdminSection; item?: string }
  | { page: "site-settings" }
  | { page: "dashboards"; slug?: string }
  | { page: "bi-setup"; open?: boolean; next?: string; error?: string };

/** The parts of Administration → Users & access. */
export const ADMIN_SECTIONS = ["overview", "users", "roles", "groups", "permissions", "resources"] as const;
export type AdminSection = (typeof ADMIN_SECTIONS)[number];

function parse(hash: string): Route {
  const [path, query = ""] = hash.replace(/^#/, "").split("?");
  const params = new URLSearchParams(query);
  const [, section, first, second] = path.split("/").map((part) => (part ? decodeURIComponent(part) : part));
  switch (section) {
    case "login":
      return { page: "login", returnTo: params.get("next") ?? undefined };
    case "register":
      return { page: "register" };
    case "app":
      return { page: "overview" };
    case "inbox":
      return { page: "inbox" };
    case "submissions":
      return { page: "submissions" };
    case "forms":
      if (!first) return { page: "catalog" };
      if (!second) return { page: "form-detail", formId: first };
      return { page: "form", formId: first, instanceId: second === "new" ? undefined : second, parentId: params.get("parent") ?? undefined };
    case "design":
      if (!first) return { page: "design" };
      if (first === "new") return { page: "builder", template: params.get("template") ?? undefined, parentOf: params.get("parentOf") ?? undefined };
      return { page: "builder", formId: first, tab: params.get("tab") ?? undefined };
    case "connections":
      if (!first) return { page: "connections" };
      if (first === "new") return { page: "connection-editor", connectionType: (["dhis2", "fhir", "hl7v2"] as const).find((t) => t === params.get("type")) ?? "http" };
      if (second === "edit") return { page: "connection-editor", connectionId: first };
      return { page: "connection", connectionId: first };
    case "dashboards":
      return { page: "dashboards", slug: first || undefined };
    case "bi":
      return { page: "bi-setup", open: params.get("open") === "1", next: params.get("next") ?? undefined, error: params.get("error") ?? undefined };
    case "admin": {
      if (first === "settings") return { page: "site-settings" };
      const adminSection = ADMIN_SECTIONS.find((name) => name === first) ?? "overview";
      return { page: "admin", section: adminSection, item: second || undefined };
    }
  }
  return { page: "home" };
}

const subscribe = (notify: () => void) => {
  window.addEventListener("hashchange", notify);
  return () => window.removeEventListener("hashchange", notify);
};

/** A small hash router — no server rewrites needed wherever the build is mounted. */
export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash);
  return parse(hash);
}

export const overviewHref = "#/app";
export const inboxHref = "#/inbox";
export const submissionsHref = "#/submissions";
export const formsHref = "#/forms";
export const designHref = "#/design";

export const formDetailHref = (formId: string) => `#/forms/${encodeURIComponent(formId)}`;
/** A form to fill in: an instance, or a new one — of `parentId` for a sub-form record. */
export const formHref = (formId: string, instanceId?: string, parentId?: string) =>
  `#/forms/${encodeURIComponent(formId)}/${instanceId ?? "new"}${!instanceId && parentId ? `?parent=${encodeURIComponent(parentId)}` : ""}`;
export const builderHref = (formId?: string, template?: string) =>
  formId ? `#/design/${encodeURIComponent(formId)}` : `#/design/new${template ? `?template=${template}` : ""}`;
/** A new form that will be a sub-form of `parentFormId` (only filled in from it). */
export const newSubformHref = (parentFormId: string) => `#/design/new?parentOf=${encodeURIComponent(parentFormId)}`;

export const connectionsHref = "#/connections";
export const connectionHref = (connectionId: string) => `#/connections/${encodeURIComponent(connectionId)}`;
/** Edit a connection, or create one of `type` (an HTTP connection by default). */
export const connectionEditHref = (connectionId?: string, type: ConnectionType = "http") =>
  connectionId ? `${connectionHref(connectionId)}/edit` : `#/connections/new${type === "http" ? "" : `?type=${type}`}`;

/** Administration: a section, and one user / role / group / permission in it (`new` to create one). */
export const adminHref = (section: AdminSection = "overview", item?: string) =>
  section === "overview" && !item ? "#/admin" : `#/admin/${section}${item ? `/${encodeURIComponent(item)}` : ""}`;

/** Administration → Platform settings: landing page, platform name, public texts. */
export const siteSettingsHref = "#/admin/settings";

/** Dashboards (Superset): one of them, or the first the caller may see. */
export const dashboardHref = (slug?: string) => (slug ? `#/dashboards/${encodeURIComponent(slug)}` : "#/dashboards");
export const biSetupHref = () => "#/bi/setup";

export const loginHref = (next?: string) => (next ? `#/login?${new URLSearchParams({ next })}` : "#/login");

export function navigate(href: string): void {
  window.location.hash = href;
}
