/**
 * Permission keys, as the server reads them (`smartai/auth/permissions.py`):
 *
 *   organisation:application:resource[:subresource]   a Casdoor permission's resource
 *   …:action                                           one grant (resource × action)
 *
 * `*` matches any segment; a grant without a sub-resource covers all of them;
 * the action `*` or `manage` covers every action.
 */

export type ResourceKey = { organization: string; application: string; resource: string; sub?: string };

const SEGMENT = /^(\*|[A-Za-z0-9][A-Za-z0-9_.-]{0,99})$/;

export const isSegment = (value: string) => SEGMENT.test(value);

export function formatKey({ organization, application, resource, sub }: ResourceKey): string {
  return [organization, application, resource, ...(sub ? [sub] : [])].join(":");
}

export function parseKey(value: string): ResourceKey | null {
  const parts = value.trim().split(":");
  if (parts.length < 3 || parts.length > 4 || !parts.every(isSegment)) return null;
  const [organization, application, resource, sub] = parts;
  return { organization, application, resource, ...(sub ? { sub } : {}) };
}

/** Every grant of a permission: `key:action`. */
export function grantsOf(resources: string[], actions: string[]): string[] {
  return resources.flatMap((resource) => actions.map((action) => `${resource}:${action.toLowerCase()}`));
}

/** A Casdoor-safe name from free text: "Lab results (night)" -> "lab-results-night". */
export function slugify(value: string, limit = 60): string {
  return (
    value
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, limit)
      .replace(/-+$/, "") || ""
  );
}

/** `role:nurse` / `group:ward-a` / `direct` -> a short label. */
export function viaLabel(via: string): string {
  if (via === "direct") return "assigned directly";
  const [kind, name] = via.split(":");
  return kind === "group" ? `group ${name}` : kind === "role" ? `via role ${name}` : via;
}

export type GrantTree = { resource: string; sub?: string; actions: { action: string; effect: "allow" | "deny"; sources: string[] }[] }[];

/** Grants grouped by resource (and sub-resource), for "what can this person do". */
export function groupGrants(grants: { grant: string; effect: "allow" | "deny"; permission: string; via: string[] }[]): GrantTree {
  const byKey = new Map<string, GrantTree[number]>();
  for (const grant of grants) {
    const parts = grant.grant.split(":");
    const action = parts.pop()!;
    const [, , resource, sub] = parts;
    const id = parts.join(":");
    const entry = byKey.get(id) ?? { resource, sub, actions: [] };
    const existing = entry.actions.find((a) => a.action === action && a.effect === grant.effect);
    const sources = grant.via.map(viaLabel);
    if (existing) existing.sources = [...new Set([...existing.sources, ...sources])];
    else entry.actions.push({ action, effect: grant.effect, sources });
    byKey.set(id, entry);
  }
  return [...byKey.values()].sort((a, b) => `${a.resource}:${a.sub ?? ""}`.localeCompare(`${b.resource}:${b.sub ?? ""}`));
}
