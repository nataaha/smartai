import { createContext, useContext, type ReactNode } from "react";
import type { FormsClient } from "./api";

const FormsClientContext = createContext<FormsClient | null>(null);

/** Makes the API client available to the form hooks and to fields that upload or look things up. */
export function FormsProvider({ client, children }: { client: FormsClient; children: ReactNode }) {
  return <FormsClientContext.Provider value={client}>{children}</FormsClientContext.Provider>;
}

export function useFormsClient(): FormsClient {
  const client = useContext(FormsClientContext);
  if (!client) throw new Error("Wrap the form in <FormsProvider client={createFormsClient(...)}>");
  return client;
}

/** For components that work without a server (a form with no uploads or API lookups). */
export function useOptionalFormsClient(): FormsClient | null {
  return useContext(FormsClientContext);
}
