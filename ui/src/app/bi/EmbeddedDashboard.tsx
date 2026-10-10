/** One Superset dashboard, embedded with `@superset-ui/embedded-sdk`. The Superset
 * address and the guest tokens come from the API (`POST /bi/dashboards/{slug}/embed`),
 * which only answers users allowed to see that dashboard. */
import { embedDashboard } from "@superset-ui/embedded-sdk";
import { useEffect, useRef, useState } from "react";
import { useBiClient } from "../../bi";
import { ErrorNote } from "../workspace/ui";

export function EmbeddedDashboard({ slug, title }: { slug: string; title: string }) {
  const client = useBiClient();
  const mountPoint = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    let unmount: (() => void) | undefined;
    setError(null);
    setLoading(true);
    (async () => {
      const first = await client.embed(slug);
      if (cancelled || !mountPoint.current) return;
      // The first token came with the address; later ones (the SDK refreshes them) are fetched again.
      let pending: string | null = first.guest_token;
      const dashboard = await embedDashboard({
        id: first.embedded_id,
        supersetDomain: first.superset_domain,
        mountPoint: mountPoint.current,
        fetchGuestToken: async () => {
          const token = pending ?? (await client.embed(slug)).guest_token;
          pending = null;
          return token;
        },
        dashboardUiConfig: { hideTitle: true, filters: { expanded: false } },
        iframeTitle: title,
      });
      if (cancelled) dashboard.unmount();
      else unmount = dashboard.unmount;
    })()
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
      unmount?.();
    };
  }, [client, slug, title]);

  return (
    <div className="relative">
      {error ? <ErrorNote error={error} /> : null}
      {loading && !error && (
        <p className="absolute inset-x-0 top-6 text-center text-sm text-slate-500" role="status">
          Loading dashboard…
        </p>
      )}
      <div
        ref={mountPoint}
        data-testid="dashboard-frame"
        className={`h-[calc(100vh-13rem)] min-h-[480px] overflow-hidden rounded-xl border border-slate-200 bg-white [&>iframe]:size-full [&>iframe]:border-0 ${error ? "hidden" : ""}`}
      />
    </div>
  );
}
