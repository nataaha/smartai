import { createContext, useContext, type ReactNode } from "react";
import type { BiClient } from "./api";

const BiClientContext = createContext<BiClient | null>(null);

export function BiProvider({ client, children }: { client: BiClient; children: ReactNode }) {
  return <BiClientContext.Provider value={client}>{children}</BiClientContext.Provider>;
}

export function useBiClient(): BiClient {
  const client = useContext(BiClientContext);
  if (!client) throw new Error("Wrap the app in <BiProvider client={createBiClient(...)}>");
  return client;
}
