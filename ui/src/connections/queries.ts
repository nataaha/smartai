/** TanStack Query hooks over the connections API. They need <QueryClientProvider> and <ConnectionsProvider>. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useConnectionsClient } from "./ConnectionsProvider";
import type { BackfillRange, Connection, ConnectionCreate, ConnectionTest, ConnectionUpdate, Dhis2Stream } from "./types";

export const connectionKeys = {
  all: ["connections"] as const,
  me: () => ["connections", "me"] as const,
  list: () => ["connections", "list"] as const,
  one: (id: string) => ["connections", id] as const,
  runs: (id: string) => ["connections", id, "runs"] as const,
};

/** What the caller may do with connections (`workflow:*` permissions) — drives the navigation. */
export function useConnectionsMe() {
  const client = useConnectionsClient();
  return useQuery({ queryKey: connectionKeys.me(), queryFn: client.getMe, staleTime: 5 * 60 * 1000 });
}

export function useConnections(enabled = true) {
  const client = useConnectionsClient();
  return useQuery({ queryKey: connectionKeys.list(), queryFn: client.list, enabled, refetchInterval: 30_000 });
}

export function useConnection(id: string | undefined) {
  const client = useConnectionsClient();
  return useQuery({
    queryKey: connectionKeys.one(id ?? ""),
    queryFn: () => client.get(id!),
    enabled: Boolean(id),
    // Follow a run while it is going.
    refetchInterval: (query) => (query.state.data?.last_status === "running" ? 5_000 : false),
  });
}

export function useConnectionRuns(id: string) {
  const client = useConnectionsClient();
  return useQuery({
    queryKey: connectionKeys.runs(id),
    queryFn: () => client.runs(id),
    refetchInterval: (query) => (query.state.data?.some((run) => run.status === "running") ? 5_000 : 30_000),
  });
}

function useInvalidate() {
  const queryClient = useQueryClient();
  return (id?: string) => {
    queryClient.invalidateQueries({ queryKey: connectionKeys.list() });
    if (id) queryClient.invalidateQueries({ queryKey: connectionKeys.one(id) });
  };
}

export function useSaveConnection(id?: string) {
  const client = useConnectionsClient();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: ConnectionCreate | ConnectionUpdate): Promise<Connection> =>
      id ? client.update(id, body as ConnectionUpdate) : client.create(body as ConnectionCreate),
    onSuccess: (saved) => invalidate(saved.id),
  });
}

export type ConnectionAction =
  | "start"
  | "stop"
  | "run"
  | "delete"
  | "reindex"
  | { run: Dhis2Stream }
  | { backfill: BackfillRange };

/** start / stop / run now (DHIS2: `{ run: stream }`) / backfill (DHIS2) / reindex / delete on one connection. */
export function useConnectionAction(id: string) {
  const client = useConnectionsClient();
  const invalidate = useInvalidate();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (action: ConnectionAction) => {
      if (typeof action === "object") {
        return "run" in action ? client.runNow(id, action.run) : client.backfill(id, action.backfill);
      }
      if (action === "start") return client.start(id);
      if (action === "stop") return client.stop(id);
      if (action === "run") return client.runNow(id);
      if (action === "reindex") return client.reindex(id);
      return client.remove(id);
    },
    onSuccess: () => {
      invalidate(id);
      queryClient.invalidateQueries({ queryKey: connectionKeys.runs(id) });
    },
  });
}

export function useTestConnection(id?: string) {
  const client = useConnectionsClient();
  return useMutation({ mutationFn: (body: ConnectionTest) => client.test(body, id) });
}
