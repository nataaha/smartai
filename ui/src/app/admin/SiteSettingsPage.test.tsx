import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { DEFAULT_SITE, SiteProvider, type SiteClient, type SiteSettings } from "../../site";
import { LoginPage } from "../AuthPages";
import { SiteSettingsPage } from "./SiteSettingsPage";

function wrap(client: Partial<SiteClient>, ui: ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <SiteProvider client={client as SiteClient}>{ui}</SiteProvider>
    </QueryClientProvider>,
  );
}

describe("SiteSettingsPage", () => {
  it("saves the start page and texts", async () => {
    const user = userEvent.setup();
    const update = vi.fn(async (body: SiteSettings) => body);
    wrap(
      {
        getSettings: async () => DEFAULT_SITE,
        getMe: async () => ({ can_edit: true, updated_by: null, updated_at: null }),
        update,
      },
      <SiteSettingsPage />,
    );
    await user.click(await screen.findByRole("radio", { name: "Sign-in (/login)" }));
    const name = screen.getByLabelText("Platform name");
    await user.clear(name);
    await user.type(name, "Health Atlas");
    await user.type(screen.getByLabelText("Sign-in notice"), "Maintenance tonight");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(update.mock.calls[0][0]).toEqual({ ...DEFAULT_SITE, landing_page: "login", platform_name: "Health Atlas", login_notice: "Maintenance tonight" });
    expect(await screen.findByRole("status")).toHaveTextContent("Saved.");
  });

  it("is closed to everyone but platform administrators", async () => {
    wrap({ getSettings: async () => DEFAULT_SITE, getMe: async () => ({ can_edit: false, updated_by: null, updated_at: null }) }, <SiteSettingsPage />);
    expect(await screen.findByText("Only platform administrators change these settings")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
  });
});

describe("LoginPage", () => {
  it("shows the settings as text, never as markup", async () => {
    const notice = '<img src=x onerror="alert(1)">';
    wrap({ getSettings: async () => ({ ...DEFAULT_SITE, platform_name: "Health Atlas", login_notice: notice }) }, <LoginPage />);
    expect(await screen.findByRole("heading", { name: "Sign in to Health Atlas" })).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent(notice);
    expect(document.querySelector("img")).toBeNull();
  });
});
