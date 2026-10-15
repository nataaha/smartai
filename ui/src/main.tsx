import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { AdminProvider, createAdminClient } from "./admin";
import { App } from "./app/App";
import { getToken } from "./app/token";
import { setSession } from "./auth/session";
import { BiProvider, createBiClient } from "./bi";
import { ConnectionsProvider, createConnectionsClient } from "./connections";
import { ApiError, createFormsClient, FormsProvider } from "./forms";
import { createSiteClient, SiteProvider } from "./site";
import "./index.css";

// A 401 means the session is gone (expired, revoked): sign out, and the workspace shows the sign-in page.
const onError = (error: unknown) => {
  if (error instanceof ApiError && error.status === 401) setSession(null);
};

const queryClient = new QueryClient({
  queryCache: new QueryCache({ onError }),
  mutationCache: new MutationCache({ onError }),
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
});

// Same origin by default: `pnpm dev` proxies /forms, /connections, /bi, /auth and /site to the FastAPI app.
const client = createFormsClient({ baseUrl: import.meta.env.VITE_API_URL ?? "", getToken });
const connections = createConnectionsClient({ baseUrl: import.meta.env.VITE_API_URL ?? "", getToken });
const admin = createAdminClient({ baseUrl: import.meta.env.VITE_API_URL ?? "", getToken });
const bi = createBiClient({ baseUrl: import.meta.env.VITE_API_URL ?? "", getToken });
const site = createSiteClient({ baseUrl: import.meta.env.VITE_API_URL ?? "", getToken });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <FormsProvider client={client}>
        <ConnectionsProvider client={connections}>
          <AdminProvider client={admin}>
            <BiProvider client={bi}>
              <SiteProvider client={site}>
                <App />
              </SiteProvider>
            </BiProvider>
          </AdminProvider>
        </ConnectionsProvider>
      </FormsProvider>
    </QueryClientProvider>
  </StrictMode>,
);
