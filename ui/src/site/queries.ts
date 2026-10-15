/** TanStack Query hooks over the site API. They need <QueryClientProvider>; without <SiteProvider> they give the defaults. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";
import { useSiteClient } from "./SiteProvider";
import type { SiteSettings } from "./types";

export const DEFAULT_SITE: SiteSettings = {
  landing_page: "landing",
  platform_name: "SmartAI",
  tagline: "",
  hero_title: "",
  hero_highlight: "",
  hero_text: "",
  login_headline: "",
  login_message: "",
  login_notice: "",
};

export const siteKeys = {
  settings: () => ["site", "settings"] as const,
  me: () => ["site", "me"] as const,
};

/** The site settings; the defaults while loading or when the API cannot be reached. */
export function useSite() {
  const client = useSiteClient();
  const query = useQuery({ queryKey: siteKeys.settings(), queryFn: () => client!.getSettings(), enabled: Boolean(client), staleTime: 5 * 60 * 1000 });
  const site = useMemo(() => ({ ...DEFAULT_SITE, ...query.data }), [query.data]);
  return { site, isLoading: Boolean(client) && query.isLoading };
}

export function useSiteMe(enabled = true) {
  const client = useSiteClient();
  return useQuery({ queryKey: siteKeys.me(), queryFn: () => client!.getMe(), enabled: Boolean(client) && enabled, staleTime: 5 * 60 * 1000 });
}

export function useUpdateSite() {
  const client = useSiteClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: SiteSettings) => client!.update(body),
    onSuccess: (saved) => {
      queryClient.setQueryData(siteKeys.settings(), saved);
      void queryClient.invalidateQueries({ queryKey: siteKeys.me() });
    },
  });
}
