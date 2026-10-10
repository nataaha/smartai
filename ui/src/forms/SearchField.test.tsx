import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { FormsClient, LookupQuery } from "./api";
import { FormRenderer } from "./FormRenderer";
import { FormsProvider } from "./FormsProvider";
import type { DataSource, RuntimeForm, UIField } from "./types";

const FACILITIES = [
  { value: "F1", label: "Gulu Hospital", code: "GH", parent: "D1" },
  { value: "F2", label: "Lira Clinic", code: "LC", parent: "D2" },
  { value: "F3", label: "Gulu Health Centre", code: "GC", parent: "D1" },
];

function runtime(fields: UIField[], data: Record<string, unknown> = {}): RuntimeForm {
  return {
    form: { id: "referral", version: 1, status: "published", formEngine: "1.0", name: "Referral" },
    schema: {
      type: "object",
      properties: {
        district: { type: "string", title: "District" },
        facility: { type: "string", title: "Facility" },
        nationalId: { type: "string", title: "National id" },
      },
    },
    ui: { layout: { type: "grid", columns: 12, gap: 4 }, fields, steps: [] },
    rules: [],
    lookups: {},
    workflow: { state: "draft", states: ["draft", "submitted"], availableTransitions: [{ action: "submit", label: "Submit", to: "submitted", requireComment: false }] },
    permissions: { canView: true, canEdit: true, canSubmit: true, actions: { submit: true } },
    context: { user: { id: "ada", roles: [], groups: [], isAdmin: false }, mode: "edit" },
    instance: null,
    data,
  };
}

const source: DataSource = { type: "connection", connection: "c1", resource: "facilities", mode: "cache" };

function setup(definition: RuntimeForm) {
  const client = {
    lookup: vi.fn(async (connection: string, query: LookupQuery) => {
      let options = FACILITIES;
      if (query.ids?.length) options = options.filter((o) => query.ids!.includes(o.value));
      else if (query.q) options = options.filter((o) => o.label.toLowerCase().includes(query.q!.toLowerCase()));
      if (query.parent) options = options.filter((o) => o.parent === query.parent);
      return { connection_id: connection, resource: "facilities", mode: query.mode ?? "cache", options, cached: false };
    }),
    fetchOptions: vi.fn(async () => []),
  };
  const onSubmit = vi.fn();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <FormsProvider client={client as unknown as FormsClient}>
        <FormRenderer definition={definition} onSubmit={onSubmit} />
      </FormsProvider>
    </QueryClientProvider>,
  );
  return { client, onSubmit, user: userEvent.setup() };
}

describe("search fields backed by a connection", () => {
  it("searches as the user types and stores the chosen value", async () => {
    const { client, onSubmit, user } = setup(runtime([{ name: "facility", component: "search", dataSource: source }]));
    const input = screen.getByRole("combobox", { name: "Facility" });
    await user.click(input);
    expect(screen.getByText("Type at least 2 characters")).toBeInTheDocument();
    await user.type(input, "gulu");
    expect(await screen.findByRole("option", { name: /Gulu Hospital/ })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Gulu HospitalGH", "Gulu Health CentreGC"]),
    );
    expect(client.lookup).toHaveBeenLastCalledWith("c1", expect.objectContaining({ q: "gulu", resource: "facilities", mode: "cache" }));

    await user.click(screen.getByRole("option", { name: /Gulu Health Centre/ }));
    expect(input).toHaveValue("Gulu Health Centre");
    await user.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ facility: "F3" });
  });

  it("shows the label of a stored value and filters by a parent field", async () => {
    const fields: UIField[] = [
      { name: "district" },
      { name: "facility", component: "search", dataSource: { ...source, parentField: "district" } },
    ];
    const { client, user } = setup(runtime(fields, { facility: "F2" }));
    const input = screen.getByRole("combobox", { name: "Facility" });
    // No district yet: nothing to search in.
    expect(input).toBeDisabled();

    await user.type(screen.getByLabelText("District"), "D1");
    await waitFor(() => expect(input).toBeEnabled());
    await waitFor(() => expect(input).toHaveValue("Lira Clinic"));
    await user.click(input);
    await user.type(input, "gu");
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(2));
    expect(client.lookup).toHaveBeenLastCalledWith("c1", expect.objectContaining({ q: "gu", parent: "D1" }));
  });
});

describe("text fields checked against a connection", () => {
  it("says whether the connection knows the value", async () => {
    const lookup: DataSource = { ...source, mode: "live", message: "Unknown facility code." };
    const { user } = setup(runtime([{ name: "nationalId", lookup }]));
    await user.type(screen.getByLabelText("National id"), "F1");
    expect(await screen.findByText("✓ Gulu Hospital")).toBeInTheDocument();
    await user.type(screen.getByLabelText("National id"), "x");
    expect(await screen.findByText("Unknown facility code.")).toBeInTheDocument();
  });
});
