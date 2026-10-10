/** Types of the FastAPI `/auth/admin` routes (snake_case, as the API sends them). */

export type AreaCapabilities = { read: boolean; write: boolean; update: boolean; delete: boolean };
export type AdminArea = "users" | "roles" | "groups" | "permissions";

export type AdminCapabilities = Record<AdminArea, AreaCapabilities> & {
  any: boolean;
  manage_all_organizations: boolean;
};

export type ActionInfo = { name: string; label: string; description: string };
export type AccessLevel = { level: string; label: string; actions: string[] };

export type AdminMe = {
  organization: string | null;
  application: string;
  user: string | null;
  is_admin: boolean;
  capabilities: AdminCapabilities;
  actions: ActionInfo[];
  default_group: string;
  levels: Record<string, AccessLevel[]>;
  available: boolean;
};

export type Overview = {
  organization: string;
  users: number;
  disabled_users: number;
  roles: number;
  groups: number;
  permissions: number;
  users_without_role: number;
};

export type AdminUser = {
  name: string;
  id: string;
  display_name: string;
  email: string;
  phone: string;
  avatar: string;
  created_time: string;
  email_verified: boolean;
  is_admin: boolean;
  is_forbidden: boolean;
  groups: string[];
  roles: string[];
};

export type UserList = { items: AdminUser[]; total: number };
export type UserQuery = { q?: string; group?: string; role?: string; status?: "active" | "disabled"; offset?: number; limit?: number };

export type UserCreate = {
  name: string;
  display_name?: string;
  email?: string;
  phone?: string;
  password?: string;
  groups?: string[];
  roles?: string[];
};
export type UserUpdate = Partial<Omit<UserCreate, "name">> & { is_forbidden?: boolean };

export type Role = {
  name: string;
  display_name: string;
  description: string;
  is_enabled: boolean;
  users: string[];
  groups: string[];
  roles: string[];
  permissions: string[];
  generated: boolean;
};
export type RoleInput = Partial<Omit<Role, "generated">> & { name?: string };

export type Group = {
  name: string;
  display_name: string;
  parent: string | null;
  type: string;
  is_enabled: boolean;
  members: string[];
  roles: string[];
  permissions: string[];
  generated: boolean;
};
export type GroupInput = {
  name?: string;
  display_name?: string;
  parent?: string | null;
  clear_parent?: boolean;
  is_enabled?: boolean;
  members?: string[];
  roles?: string[];
};

export type Effect = "allow" | "deny";
export type Permission = {
  name: string;
  display_name: string;
  description: string;
  is_enabled: boolean;
  resources: string[];
  actions: string[];
  effect: Effect;
  users: string[];
  groups: string[];
  roles: string[];
  grants: string[];
  generated: boolean;
};
export type PermissionInput = Partial<Omit<Permission, "grants" | "generated">>;

export type ResourceKind = "system" | "form" | "integration" | "dashboard" | "custom";
export type ResourceEntry = {
  kind: ResourceKind;
  resource: string;
  sub: string | null;
  display_name: string;
  key: string;
  subresources: { name: string; display_name: string }[];
  provisioned: boolean;
  roles: string[];
  group: string | null;
};
export type ProvisionRequest = { kind: ResourceKind; resource: string; sub?: string | null; display_name?: string };
export type ProvisionResult = { created: string[]; existing: string[] };

export type HeldRole = { name: string; via: string[] };
export type EffectiveGrant = { grant: string; effect: Effect; permission: string; via: string[] };
export type UserAccess = {
  organization: string;
  user: string;
  is_admin: boolean;
  groups: Record<string, string[]>;
  roles: HeldRole[];
  grants: EffectiveGrant[];
};
