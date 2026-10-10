import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { AdminProvider, type AdminClient, type AdminMe, type ResourceEntry } from "../../admin";
import { AdminPage } from "./AdminPage";
import { PermissionBuilder } from "./PermissionBuilder";

const caps = { read: true, write: true, update: true, delete: true };
const ME: AdminMe = {
  organization: "moh",
  application: "smartai",
  user: "root",
  is_admin: true,
  capabilities: { users: caps, roles: caps, groups: caps, permissions: caps, any: true, manage_all_organizations: false },
  actions: [
    { name: "read", label: "View", description: "" },
    { name: "review", label: "Review", description: "" },
    { name: "approve", label: "Approve", description: "" },
    { name: "manage", label: "Full control", description: "" },
  ],
  default_group: "default",
  levels: { form: [{ level: "viewer", label: "Viewer", actions: ["read"] }] },
  available: true,
};

const CATALOGUE: ResourceEntry[] = [
  {
    kind: "form",
    resource: "lab-request",
    sub: null,
    display_name: "Lab request",
    key: "moh:smartai:lab-request",
    subresources: [{ name: "lab-result", display_name: "Lab result" }],
    provisioned: true,
    roles: ["form-lab-request-viewer"],
    group: "form-lab-request-team",
  },
  { kind: "system", resource: "users", sub: null, display_name: "Users", key: "moh:smartai:users", subresources: [], provisioned: true, roles: [], group: null },
];

function wrap(client: Partial<AdminClient>, ui: ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <AdminProvider client={client as AdminClient}>{ui}</AdminProvider>
    </QueryClientProvider>,
  );
}

describe("PermissionBuilder", () => {
  it("builds keys from the catalogue and previews the grants", async () => {
    const user = userEvent.setup();
    const onResources = vi.fn();
    const onActions = vi.fn();
    const { rerender } = render(
      <PermissionBuilder me={ME} catalogue={CATALOGUE} resources={[]} actions={["read"]} onResources={onResources} onActions={onActions} />,
    );
    await user.selectOptions(screen.getByLabelText("Resource"), "moh:smartai:lab-request");
    await user.selectOptions(screen.getByLabelText("Part"), "lab-result");
    await user.click(screen.getByRole("button", { name: /add resource/i }));
    expect(onResources).toHaveBeenCalledWith(["moh:smartai:lab-request:lab-result"]);

    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(onActions).toHaveBeenCalledWith(["read", "approve"]);

    rerender(
      <PermissionBuilder me={ME} catalogue={CATALOGUE} resources={["moh:smartai:lab-request:lab-result"]} actions={["read", "approve"]} onResources={onResources} onActions={onActions} />,
    );
    expect(screen.getByText("moh:smartai:lab-request:lab-result:approve")).toBeInTheDocument();
  });

  it("accepts a custom resource and part", async () => {
    const user = userEvent.setup();
    const onResources = vi.fn();
    render(<PermissionBuilder me={ME} catalogue={CATALOGUE} resources={[]} actions={[]} onResources={onResources} onActions={vi.fn()} />);
    await user.selectOptions(screen.getByLabelText("Resource"), "__custom__");
    await user.type(screen.getByLabelText("Resource name"), "pharmacy");
    await user.type(screen.getByLabelText("Part name"), "dispense");
    await user.click(screen.getByRole("button", { name: /add resource/i }));
    expect(onResources).toHaveBeenCalledWith(["moh:smartai:pharmacy:dispense"]);
  });
});

describe("AdminPage", () => {
  it("lists users and filters by search", async () => {
    const list = vi.fn(async (query: { q?: string } = {}) => {
      const items = [
        { name: "ann", id: "1", display_name: "Ann Nurse", email: "ann@moh.test", phone: "", avatar: "", created_time: "", email_verified: true, is_admin: false, is_forbidden: false, groups: ["ward-a"], roles: ["nurse"] },
        { name: "bob", id: "2", display_name: "Bob Lab", email: "bob@moh.test", phone: "", avatar: "", created_time: "", email_verified: true, is_admin: false, is_forbidden: true, groups: [], roles: [] },
      ].filter((u) => !query.q || u.display_name.toLowerCase().includes(query.q.toLowerCase()));
      return { items, total: items.length };
    });
    const client = {
      me: async () => ME,
      users: { list, get: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), access: vi.fn() },
      roles: { list: async () => [], get: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
      groups: { list: async () => [], get: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
    } as unknown as AdminClient;
    const user = userEvent.setup();
    wrap(client, <AdminPage section="users" />);

    const table = await screen.findByRole("table");
    expect(within(table).getByText("Ann Nurse")).toBeInTheDocument();
    expect(within(table).getByText("Disabled")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /new user/i })).toHaveAttribute("href", "#/admin/users/new");

    await user.type(screen.getByPlaceholderText(/search name/i), "bob");
    await waitFor(() => expect(within(screen.getByRole("table")).queryByText("Ann Nurse")).not.toBeInTheDocument());
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ q: "bob", offset: 0 }));
  });

  it("explains what is missing to someone without rights", async () => {
    const none = { read: false, write: false, update: false, delete: false };
    const client = {
      me: async () => ({ ...ME, is_admin: false, capabilities: { users: none, roles: none, groups: none, permissions: none, any: false, manage_all_organizations: false } }),
    } as unknown as AdminClient;
    wrap(client, <AdminPage section="overview" />);
    expect(await screen.findByText(/can't manage users here/i)).toBeInTheDocument();
  });
});
