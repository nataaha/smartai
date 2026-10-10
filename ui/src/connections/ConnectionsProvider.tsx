import { createContext, useContext, type ReactNode } from "react";
import type { ConnectionsClient } from "./api";

const ConnectionsClientContext = createContext<ConnectionsClient | null>(null);

export function ConnectionsProvider({ client, children }: { client: ConnectionsClient; children: ReactNode }) {
  return <ConnectionsClientContext.Provider value={client}>{children}</ConnectionsClientContext.Provider>;
}

export function useConnectionsClient(): ConnectionsClient {
  const client = useContext(ConnectionsClientContext);
  if (!client) throw new Error("Wrap the app in <ConnectionsProvider client={createConnectionsClient(...)}>");
  return client;
}
