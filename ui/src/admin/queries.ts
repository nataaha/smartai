/** TanStack Query hooks over the admin API. They need <QueryClientProvider> and <AdminProvider>. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAdminClient } from "./AdminProvider";
import type { GroupInput, PermissionInput, ProvisionRequest, RoleInput, UserCreate, UserQuery, UserUpdate } from "./types";

export const adminKeys = {
  all: ["admin"] as const,
  me: () => ["admin", "me"] as const,
  overview: () => ["admin", "overview"] as const,
  users: (query: UserQuery = {}) => ["admin", "users", query] as const,
  user: (name: string) => ["admin", "user", name] as const,
  access: (name: string) => ["admin", "user", name, "access"] as const,
  roles: () => ["admin", "roles"] as const,
  groups: () => ["admin", "groups"] as const,
  permissions: () => ["admin", "permissions"] as const,
  resources: () => ["admin", "resources"] as const,
};

/** What the caller may manage — drives the Administration navigation. */
export function useAdminMe() {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.me(), queryFn: client.me, staleTime: 5 * 60 * 1000 });
}

export function useOverview(enabled = true) {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.overview(), queryFn: client.overview, enabled });
}

export function useUsers(query: UserQuery = {}, enabled = true) {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.users(query), queryFn: () => client.users.list(query), enabled, placeholderData: (previous) => previous });
}

export function useUser(name: string | undefined) {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.user(name ?? ""), queryFn: () => client.users.get(name!), enabled: Boolean(name) });
}

export function useUserAccess(name: string | undefined) {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.access(name ?? ""), queryFn: () => client.users.access(name!), enabled: Boolean(name) });
}

export function useRoles(enabled = true) {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.roles(), queryFn: client.roles.list, enabled });
}

export function useGroups(enabled = true) {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.groups(), queryFn: client.groups.list, enabled });
}

export function usePermissions(enabled = true) {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.permissions(), queryFn: client.permissions.list, enabled });
}

export function useResources(enabled = true) {
  const client = useAdminClient();
  return useQuery({ queryKey: adminKeys.resources(), queryFn: client.resources, enabled });
}

/** Every change touches several lists (a role change alters users' access), so refresh them all. */
function useRefresh() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: adminKeys.all, predicate: (query) => query.queryKey[1] !== "me" });
}

export function useSaveUser(name?: string) {
  const client = useAdminClient();
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (body: UserCreate | UserUpdate) => (name ? client.users.update(name, body as UserUpdate) : client.users.create(body as UserCreate)),
    onSuccess: refresh,
  });
}

export function useSaveRole(name?: string) {
  const client = useAdminClient();
  const refresh = useRefresh();
  return useMutation({ mutationFn: (body: RoleInput) => (name ? client.roles.update(name, body) : client.roles.create(body)), onSuccess: refresh });
}

export function useSaveGroup(name?: string) {
  const client = useAdminClient();
  const refresh = useRefresh();
  return useMutation({ mutationFn: (body: GroupInput) => (name ? client.groups.update(name, body) : client.groups.create(body)), onSuccess: refresh });
}

export function useSavePermission(name?: string) {
  const client = useAdminClient();
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (body: PermissionInput) => (name ? client.permissions.update(name, body) : client.permissions.create(body)),
    onSuccess: refresh,
  });
}

export type AdminDeletable = "users" | "roles" | "groups" | "permissions";

export function useDelete(area: AdminDeletable) {
  const client = useAdminClient();
  const refresh = useRefresh();
  return useMutation({ mutationFn: (name: string) => client[area].remove(name), onSuccess: refresh });
}

export function useProvision() {
  const client = useAdminClient();
  const refresh = useRefresh();
  return useMutation({ mutationFn: (body: ProvisionRequest) => client.provision(body), onSuccess: refresh });
}

export function useBootstrap() {
  const client = useAdminClient();
  const refresh = useRefresh();
  return useMutation({ mutationFn: () => client.bootstrap(), onSuccess: refresh });
}
