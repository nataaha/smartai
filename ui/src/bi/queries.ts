/** TanStack Query hooks over the `/bi` API. They need <QueryClientProvider> and <BiProvider>. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useBiClient } from "./BiProvider";
import type { DashboardUpdate, SsoStart } from "./types";

export const biKeys = {
  all: ["bi"] as const,
  me: () => ["bi", "me"] as const,
  list: (all = false) => ["bi", "dashboards", all ? "all" : "active"] as const,
};

/** What the caller may do with dashboards (Casdoor `dashboards` grants) — drives the navigation. */
export function useBiMe() {
  const client = useBiClient();
  return useQuery({ queryKey: biKeys.me(), queryFn: client.getMe, staleTime: 5 * 60 * 1000 });
}

export function useDashboards(all = false, enabled = true) {
  const client = useBiClient();
  return useQuery({ queryKey: biKeys.list(all), queryFn: () => client.list(all), enabled });
}

export function useSyncDashboards() {
  const client = useBiClient();
  const queryClient = useQueryClient();
  return useMutation({ mutationFn: client.sync, onSuccess: () => queryClient.invalidateQueries({ queryKey: biKeys.all }) });
}

export function useUpdateDashboard() {
  const client = useBiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: DashboardUpdate }) => client.update(id, body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: biKeys.all }),
  });
}

export function useRemoveDashboard() {
  const client = useBiClient();
  const queryClient = useQueryClient();
  return useMutation({ mutationFn: client.remove, onSuccess: () => queryClient.invalidateQueries({ queryKey: biKeys.all }) });
}

/** Opens Superset signed in as the caller — in a new tab, or in this one with `sameTab`. */
export function useOpenSuperset() {
  const client = useBiClient();
  return useMutation({
    mutationFn: async ({ body, sameTab }: { body?: SsoStart; sameTab?: boolean }) => {
      // Opened before the request, so the browser does not treat it as an unrequested pop-up.
      const tab = sameTab ? null : window.open("about:blank", "_blank");
      try {
        const { url } = await client.startSso(body);
        if (tab) {
          tab.opener = null;
          tab.location.href = url;
        } else {
          window.location.assign(url);
        }
      } catch (error) {
        tab?.close();
        throw error;
      }
    },
  });
}
