import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { BiProvider, type BiClient, type BiMe, type Dashboard } from "../../bi";
import { BiSetupPage } from "./BiSetupPage";
import { DashboardsPage, TAB_LIMIT } from "./DashboardsPage";

const embedDashboard = vi.fn();
vi.mock("@superset-ui/embedded-sdk", () => ({ embedDashboard: (...args: unknown[]) => embedDashboard(...args) }));

const ME: BiMe = { organization: "moh", configured: true, capabilities: { view: true, design: false, manage: false, superset: false } };

const dashboard = (slug: string, extra: Partial<Dashboard> = {}): Dashboard => ({
  id: `id-${slug}`, slug, title: slug.toUpperCase(), position: 0, active: true, embeddable: true, can_edit: false, ...extra,
});

function wrap(client: Partial<BiClient>, ui: ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <BiProvider client={client as BiClient}>{ui}</BiProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  embedDashboard.mockReset();
  embedDashboard.mockResolvedValue({ unmount: vi.fn() });
});

describe("DashboardsPage", () => {
  it("embeds the selected dashboard with the address and token from the API", async () => {
    const embed = vi.fn().mockResolvedValue({ dashboard_id: "id-b", embedded_id: "emb-b", superset_domain: "https://bi.example.test", guest_token: "t1" });
    wrap({ getMe: async () => ME, list: async () => [dashboard("a"), dashboard("b")], embed }, <DashboardsPage slug="b" />);

    expect(await screen.findByRole("tab", { name: "B" })).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(embedDashboard).toHaveBeenCalledTimes(1));
    const params = embedDashboard.mock.calls[0][0];
    expect(params).toMatchObject({ id: "emb-b", supersetDomain: "https://bi.example.test" });
    expect(embed).toHaveBeenCalledWith("b");
    // The first token is reused; the SDK's refreshes ask the API again.
    expect(await params.fetchGuestToken()).toBe("t1");
    embed.mockResolvedValueOnce({ dashboard_id: "id-b", embedded_id: "emb-b", superset_domain: "https://bi.example.test", guest_token: "t2" });
    expect(await params.fetchGuestToken()).toBe("t2");
    expect(screen.queryByRole("button", { name: /Edit in Superset/ })).not.toBeInTheDocument();
  });

  it("switches to a drop-down beyond the tab limit", async () => {
    const many = Array.from({ length: TAB_LIMIT + 1 }, (_, i) => dashboard(`d${i}`));
    const embed = vi.fn().mockResolvedValue({ dashboard_id: "x", embedded_id: "e", superset_domain: "https://bi.example.test", guest_token: "t" });
    wrap({ getMe: async () => ME, list: async () => many, embed }, <DashboardsPage />);
    const select = await screen.findByLabelText("Dashboard");
    expect(select).toHaveValue("d0");
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
  });

  it("opens Superset signed in, from Edit in Superset", async () => {
    const user = userEvent.setup();
    const tab = { opener: {}, location: { href: "" }, close: vi.fn() };
    vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    const startSso = vi.fn().mockResolvedValue({ url: "https://bi.example.test/smartai/sso?code=abc", expires_in: 60 });
    const embed = vi.fn().mockResolvedValue({ dashboard_id: "x", embedded_id: "e", superset_domain: "https://bi.example.test", guest_token: "t" });
    wrap(
      { getMe: async () => ({ ...ME, capabilities: { ...ME.capabilities, superset: true } }), list: async () => [dashboard("a", { can_edit: true })], embed, startSso },
      <DashboardsPage />,
    );
    await user.click(await screen.findByRole("button", { name: /Edit in Superset/ }));
    await waitFor(() => expect(tab.location.href).toBe("https://bi.example.test/smartai/sso?code=abc"));
    expect(startSso).toHaveBeenCalledWith({ dashboard: "a" });
    expect(tab.opener).toBeNull();
  });

  it("says so when nothing is shared", async () => {
    wrap({ getMe: async () => ME, list: async () => [] }, <DashboardsPage />);
    expect(await screen.findByText("No dashboard has been shared with you.")).toBeInTheDocument();
    expect(embedDashboard).not.toHaveBeenCalled();
  });
});

describe("BiSetupPage", () => {
  it("syncs the dashboards from Superset", async () => {
    const user = userEvent.setup();
    const sync = vi.fn().mockResolvedValue({ added: 2, updated: 0, deactivated: 0, dashboards: [] });
    const designer = { ...ME, capabilities: { view: true, design: true, manage: false, superset: true } };
    wrap({ getMe: async () => designer, list: async () => [dashboard("a", { superset_id: 1 })], sync }, <BiSetupPage />);
    expect(await screen.findByText("dashboards:a")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Sync from Superset" }));
    expect(await screen.findByText("2 added, 0 updated.")).toBeInTheDocument();
    // Ordering and hiding are for managers only.
    expect(screen.queryByRole("button", { name: "Hide" })).not.toBeInTheDocument();
  });
});
