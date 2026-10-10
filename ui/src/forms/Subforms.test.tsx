import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { FormsClient } from "./api";
import { FormRenderer } from "./FormRenderer";
import { FormsProvider } from "./FormsProvider";
import type { FormInstance, RuntimeForm, UIField } from "./types";

const now = "2026-10-04T10:00:00Z";
const record = (id: string, formId: string, data: Record<string, unknown>, state = "draft"): FormInstance => ({
  id, formId, formVersion: 1, state, data, createdBy: "ada", parentId: "p1", parentFormId: "patient-profile", createdAt: now, updatedAt: now,
});

function runtime(overrides: Partial<RuntimeForm> & { fields: UIField[]; schema: RuntimeForm["schema"] }): RuntimeForm {
  const { fields, ...rest } = overrides;
  return {
    form: { id: "form", version: 1, status: "published", formEngine: "1.0", name: "Patient profile" },
    ui: { layout: { type: "grid", columns: 12, gap: 4 }, fields, steps: [] },
    rules: [],
    lookups: {},
    workflow: { state: "draft", states: ["draft", "submitted"], availableTransitions: [{ action: "submit", label: "Submit", to: "submitted", requireComment: false }] },
    permissions: { canView: true, canEdit: true, canSubmit: true, actions: { submit: true } },
    context: { user: { id: "ada", roles: [], groups: [], isAdmin: false }, mode: "edit" },
    instance: null,
    data: {},
    ...rest,
  };
}

const TESTS = [
  { value: "cbc", label: "Complete blood count" },
  { value: "hiv", label: "HIV test" },
];

/** The lab request form, as the server would project it for a new record of patient p1. */
const labRequest = runtime({
  form: { id: "lab-request", version: 1, status: "published", formEngine: "1.0", name: "Lab request" },
  schema: { type: "object", properties: { test: { type: "string", title: "Test", enum: ["cbc", "hiv"] } }, required: ["test"] },
  fields: [{ name: "test", component: "select", options: TESTS }],
});

function setup(definition: RuntimeForm, records: FormInstance[] = []) {
  const client = {
    listInstances: vi.fn(async () => ({ items: records, total: records.length, limit: 200, offset: 0 })),
    getRuntime: vi.fn(async () => labRequest),
    createInstance: vi.fn(async (formId: string, data: Record<string, unknown>) => record("r9", formId, data)),
    updateInstance: vi.fn(async (formId: string, id: string, data: Record<string, unknown>) => record(id, formId, data)),
    submitInstance: vi.fn(async (formId: string, id: string) => record(id, formId, {}, "submitted")),
    deleteInstance: vi.fn(async () => undefined),
    fetchOptions: vi.fn(async () => []),
  };
  const onSubmit = vi.fn();
  const onSaveDraft = vi.fn();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <FormsProvider client={client as unknown as FormsClient}>
        <FormRenderer definition={definition} onSubmit={onSubmit} onSaveDraft={onSaveDraft} />
      </FormsProvider>
    </QueryClientProvider>,
  );
  return { client, onSubmit, onSaveDraft, user: userEvent.setup() };
}

describe("tables edited in a pop-up", () => {
  const allergies = runtime({
    schema: {
      type: "object",
      properties: {
        allergies: {
          type: "array",
          title: "Allergies",
          items: {
            type: "object",
            properties: {
              allergen: { type: "string", title: "Allergen", enum: ["penicillin", "latex"] },
              reaction: { type: "string", title: "Reaction" },
            },
            required: ["allergen"],
          },
        },
      },
    },
    fields: [
      {
        name: "allergies",
        component: "table",
        props: { editMode: "dialog", itemLabel: "allergy" },
        columns: [
          { name: "allergen", component: "select", options: [{ value: "penicillin", label: "Penicillin" }, { value: "latex", label: "Latex" }] },
          { name: "reaction", component: "text" },
        ],
      },
    ],
  });

  it("adds, edits and deletes rows one at a time", async () => {
    const { user, onSaveDraft } = setup(allergies);
    expect(screen.getByText("No rows yet")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Add row" }));
    let dialog = screen.getByRole("dialog", { name: "Add allergy" });
    await user.click(within(dialog).getByRole("button", { name: "Save row" }));
    expect(await within(dialog).findByText("This field is required.")).toBeInTheDocument();
    await user.selectOptions(within(dialog).getByLabelText(/Allergen/), "Penicillin");
    await user.type(within(dialog).getByLabelText("Reaction"), "Rash");
    await user.click(within(dialog).getByRole("button", { name: "Save row" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const table = screen.getByRole("table", { name: "Allergies" });
    expect(within(table).getByText("Penicillin")).toBeInTheDocument();
    expect(within(table).getByText("Rash")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Edit row 1" }));
    dialog = screen.getByRole("dialog", { name: "Edit allergy 1" });
    expect(within(dialog).getByLabelText("Reaction")).toHaveValue("Rash");
    await user.clear(within(dialog).getByLabelText("Reaction"));
    await user.type(within(dialog).getByLabelText("Reaction"), "Hives");
    await user.click(within(dialog).getByRole("button", { name: "Save row" }));
    expect(await within(table).findByText("Hives")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Add row" }));
    dialog = screen.getByRole("dialog", { name: "Add allergy" });
    await user.selectOptions(within(dialog).getByLabelText(/Allergen/), "Latex");
    await user.click(within(dialog).getByRole("button", { name: "Save row" }));
    await waitFor(() => expect(within(table).getByText("Latex")).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Delete row 1" }));
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(within(table).queryByText("Hives")).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(onSaveDraft).toHaveBeenCalled());
    expect(onSaveDraft.mock.calls[0][0]).toEqual({ allergies: [{ allergen: "latex" }] });
  });

  it("cancels an edit without changing the row", async () => {
    const { user } = setup({ ...allergies, data: { allergies: [{ allergen: "latex", reaction: "Itch" }] } });
    await user.click(screen.getByRole("button", { name: "Edit row 1" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Reaction"), "ing");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.getByText("Itch")).toBeInTheDocument();
  });
});

describe("sub-forms", () => {
  const profile = (instance: FormInstance | null) =>
    runtime({
      schema: { type: "object", properties: { name: { type: "string", title: "Name" } } },
      fields: [{ name: "name", component: "text" }],
      subforms: [{ id: "labRequests", form: "lab-request", label: "Lab requests", columns: ["test"] }],
      instance,
    });

  it("asks to save the parent before records can be added", async () => {
    const { user, onSaveDraft, client } = setup(profile(null));
    await user.type(screen.getByLabelText("Name"), "Ada");
    expect(screen.getByText("Save patient profile first, then add lab requests.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save and continue" }));
    await waitFor(() => expect(onSaveDraft).toHaveBeenCalledWith({ name: "Ada" }));
    expect(client.listInstances).not.toHaveBeenCalled();
  });

  it("lists, adds and deletes the records of the saved instance", async () => {
    const parent = { ...record("p1", "form", { name: "Ada" }), parentId: null, parentFormId: null };
    const { user, client } = setup(profile(parent), [record("r1", "lab-request", { test: "cbc" })]);

    const list = await screen.findByRole("table", { name: "Lab requests" });
    expect(await within(list).findByText("Complete blood count")).toBeInTheDocument();
    expect(client.listInstances).toHaveBeenCalledWith("lab-request", { parentId: "p1", limit: 200 });
    expect(client.getRuntime).toHaveBeenCalledWith("lab-request", { mode: "edit", parentId: "p1" });

    await user.click(await screen.findByRole("button", { name: "Add lab request" }));
    const dialog = await screen.findByRole("dialog", { name: "New Lab request" });
    await user.selectOptions(within(dialog).getByLabelText(/Test/), "HIV test");
    await user.click(within(dialog).getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(client.submitInstance).toHaveBeenCalled());
    expect(client.createInstance).toHaveBeenCalledWith("lab-request", { test: "hiv" }, "p1");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Delete lab requests 1" }));
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(client.deleteInstance).toHaveBeenCalledWith("lab-request", "r1"));
  });
});

describe("links to records", () => {
  it("offers the records of the same parent and stores the chosen id", async () => {
    const result = runtime({
      form: { id: "lab-result", version: 1, status: "published", formEngine: "1.0", name: "Lab result" },
      schema: { type: "object", properties: { labRequest: { type: "string", format: "uuid", title: "Lab request" } } },
      fields: [{ name: "labRequest", component: "reference", props: { form: "lab-request", labelFields: ["test"] } }],
      parent: { ...record("p1", "patient-profile", { name: "Ada" }), parentId: null },
    });
    const id = "6f1c1f8e-58f5-4b9a-9f0e-6c3c2f1d9a10";
    const { user, client, onSaveDraft } = setup(result, [record(id, "lab-request", { test: "cbc" })]);

    const select = screen.getByLabelText("Lab request");
    expect(await within(select).findByRole("option", { name: "Complete blood count" })).toBeInTheDocument();
    expect(client.listInstances).toHaveBeenCalledWith("lab-request", { parentId: "p1", limit: 200 });
    await user.selectOptions(select, "Complete blood count");
    await user.click(screen.getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(onSaveDraft).toHaveBeenCalledWith({ labRequest: id }));
  });
});
