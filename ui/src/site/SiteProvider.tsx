import { createContext, useContext, type ReactNode } from "react";
import type { SiteClient } from "./api";

const SiteClientContext = createContext<SiteClient | null>(null);

export function SiteProvider({ client, children }: { client: SiteClient; children: ReactNode }) {
  return <SiteClientContext.Provider value={client}>{children}</SiteClientContext.Provider>;
}

/** The client, or null outside a <SiteProvider> (pages then show the defaults). */
export function useSiteClient(): SiteClient | null {
  return useContext(SiteClientContext);
}
