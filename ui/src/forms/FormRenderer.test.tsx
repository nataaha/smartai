import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { FormsClient } from "./api";
import { FormRenderer, type FormRendererProps } from "./FormRenderer";
import { FormsProvider } from "./FormsProvider";
import { sampleRuntime } from "./testing";
import type { FileRef, RuntimeForm } from "./types";

let uploads = 0;
function fakeClient() {
  return {
    uploadFiles: vi.fn(async (files: File[]): Promise<FileRef[]> =>
      files.map((file) => ({ id: `file-${++uploads}`, filename: file.name, contentType: file.type, size: file.size })),
    ),
    getFileBlob: vi.fn(async () => new Blob(["x"], { type: "image/png" })),
    fetchOptions: vi.fn(async () => []),
  };
}

function setup(props: Partial<FormRendererProps> = {}, definition: RuntimeForm = sampleRuntime()) {
  const client = fakeClient();
  const onSubmit = vi.fn();
  const onSaveDraft = vi.fn();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <FormsProvider client={client as unknown as FormsClient}>
        <FormRenderer definition={definition} onSubmit={onSubmit} onSaveDraft={onSaveDraft} {...props} />
      </FormsProvider>
    </QueryClientProvider>,
  );
  return { client, onSubmit, onSaveDraft, user: userEvent.setup() };
}

const image = (name: string, size = 10) => new File([new Uint8Array(size)], name, { type: "image/png" });
const next = (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole("button", { name: "Next" }));

async function fillIdentity(user: ReturnType<typeof userEvent.setup>, age = "36") {
  await user.type(screen.getByLabelText(/First name/), "Ada");
  await user.type(screen.getByLabelText(/Last name/), "Okello");
  await user.type(screen.getByLabelText(/Date of birth/), "1990-05-17");
  await user.type(screen.getByLabelText(/^Age/), age);
}

describe("FormRenderer", () => {
  it("validates a step before moving on and computes calculated fields", async () => {
    const { user } = setup();
    await next(user);
    expect(await screen.findAllByText("This field is required.")).toHaveLength(4);
    expect(screen.getByRole("heading", { name: "Identity" })).toBeInTheDocument();

    await fillIdentity(user);
    await waitFor(() => expect(screen.getByLabelText(/Full name/)).toHaveValue("Ada Okello"));
    expect(screen.getByLabelText(/Full name/)).toBeDisabled();
    await next(user);
    expect(await screen.findByRole("heading", { name: "Address & contacts" })).toBeInTheDocument();
  });

  it("shows conditional fields only while their condition holds", async () => {
    const { user } = setup();
    await fillIdentity(user, "9");
    await next(user);
    await screen.findByRole("heading", { name: "Address & contacts" });

    expect(screen.queryByLabelText(/District/)).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText(/Country/), "Uganda");
    expect(await screen.findByLabelText(/District/)).toBeInTheDocument();

    expect(screen.queryByLabelText(/Guardian name/)).not.toBeInTheDocument();
    await user.click(screen.getByLabelText(/Has a guardian/));
    expect(await screen.findByLabelText(/Guardian name/)).toBeInTheDocument();

    // Required by a rule, not by the schema.
    await next(user);
    expect(await screen.findByText("Enter the guardian's name.")).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText(/Country/), "Kenya");
    await waitFor(() => expect(screen.queryByLabelText(/District/)).not.toBeInTheDocument());
  });

  it("edits table rows with add and remove", async () => {
    const { user, onSaveDraft } = setup();
    await fillIdentity(user);
    await next(user);
    await screen.findByRole("heading", { name: "Address & contacts" });

    await user.click(screen.getByRole("button", { name: "Add row" }));
    await user.click(screen.getByRole("button", { name: "Add row" }));
    await user.type(screen.getByLabelText("Name 1"), "Sam");
    await user.type(screen.getByLabelText("Phone 1"), "abc");
    await user.type(screen.getByLabelText("Name 2"), "Joy");
    await user.type(screen.getByLabelText("Phone 2"), "+256700000000");
    await user.selectOptions(screen.getByLabelText("Relationship 2"), "spouse");

    await user.selectOptions(screen.getByLabelText(/Country/), "Kenya");
    await next(user);
    expect(await screen.findByText("Not in the expected format.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Remove row 1" }));
    await user.click(screen.getAllByRole("button", { name: "Save draft" })[0]);
    await waitFor(() => expect(onSaveDraft).toHaveBeenCalled());
    expect(onSaveDraft.mock.calls[0][0]).toMatchObject({
      fullName: "Ada Okello",
      country: "KE",
      contacts: [{ name: "Joy", phone: "+256700000000", relationship: "spouse" }],
    });
  });

  it("uploads one or several images, shows them and submits their references", async () => {
    const { user, client, onSubmit } = setup();
    await fillIdentity(user);
    await next(user);
    await user.selectOptions(await screen.findByLabelText(/Country/), "Kenya");
    await next(user);
    await screen.findByRole("heading", { name: "Photos" });

    // Required single image.
    await next(user);
    expect(await screen.findByText("This field is required.")).toBeInTheDocument();
    await user.upload(screen.getByLabelText("Patient photo"), image("face.png"));
    expect(await screen.findByAltText("face.png")).toBeInTheDocument();

    // Several at once, with the limits enforced before anything is sent.
    const documents = screen.getByLabelText("Supporting documents");
    await user.upload(documents, [image("id.png"), image("letter.png")]);
    expect(await screen.findByAltText("letter.png")).toBeInTheDocument();
    await user.upload(documents, [1, 2, 3, 4].map((n) => image(`more-${n}.png`)));
    expect(await screen.findByText("You can add 3 more images (at most 5).")).toBeInTheDocument();
    await user.upload(documents, image("huge.png", 11 * 1024 * 1024));
    expect(await screen.findByText("huge.png is larger than 10 MB.")).toBeInTheDocument();
    expect(client.uploadFiles).toHaveBeenCalledTimes(2);

    await user.click(screen.getByRole("button", { name: "Remove id.png" }));
    expect(screen.queryByAltText("id.png")).not.toBeInTheDocument();

    await next(user);
    await user.type(await screen.findByLabelText(/Consultation fee/), "50000");
    await user.type(screen.getByLabelText(/Discount/), "5000");
    await waitFor(() => expect(screen.getByLabelText(/Amount due/)).toHaveValue(45000));
    await next(user);

    // Review step: a read-only summary, images included.
    const review = await screen.findByRole("region", { name: "Review" });
    expect(within(review).getByText("Ada Okello")).toBeInTheDocument();
    expect(within(review).getByText("Kenya")).toBeInTheDocument();
    expect(within(review).getByAltText("face.png")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    const data = onSubmit.mock.calls[0][0];
    expect(data).toMatchObject({ firstName: "Ada", age: 36, country: "KE", fee: 50000, discount: 5000, amountDue: 45000 });
    expect(data.photo).toMatchObject({ filename: "face.png", contentType: "image/png" });
    expect(data.documents.map((file: FileRef) => file.filename)).toEqual(["letter.png"]);
    expect(data).not.toHaveProperty("district");
  });

  it("jumps to the step holding an error the server reported", async () => {
    const definition = sampleRuntime();
    const { rerender } = render(<div />);
    const queryClient = new QueryClient();
    const tree = (errors?: Record<string, string[]>) => (
      <QueryClientProvider client={queryClient}>
        <FormRenderer definition={definition} errors={errors} />
      </QueryClientProvider>
    );
    rerender(tree());
    rerender(tree({ discount: ["The discount cannot be more than the fee."], _form: ["Try again later."] }));
    expect(await screen.findByRole("heading", { name: "Billing" })).toBeInTheDocument();
    expect(screen.getByText("The discount cannot be more than the fee.")).toBeInTheDocument();
    expect(screen.getByText("Try again later.")).toBeInTheDocument();
  });

  it("renders a read-only view with images and no controls", async () => {
    const photo = { id: "f1", filename: "face.png", contentType: "image/png", size: 2048 };
    const data = { firstName: "Ada", lastName: "Okello", fullName: "Ada Okello", age: 36, country: "UG", district: "Gulu", photo, contacts: [{ name: "Joy", phone: "+256700000000" }] };
    const definition = sampleRuntime({
      data,
      permissions: { canView: true, canEdit: false, canSubmit: false, actions: {} },
      context: { user: { id: "sup", roles: ["supervisor"], groups: [], isAdmin: false }, mode: "view" },
    });
    const { client } = setup({}, definition);

    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Submit|Save draft|Next/ })).not.toBeInTheDocument();
    expect(screen.getByText("Uganda")).toBeInTheDocument();
    expect(screen.getByText("Gulu")).toBeInTheDocument();
    expect(screen.getByText("Joy")).toBeInTheDocument();
    expect(await screen.findByAltText("face.png")).toBeInTheDocument();
    expect(client.getFileBlob).toHaveBeenCalledWith("f1");
    expect(screen.queryByText("Guardian name")).not.toBeInTheDocument(); // hidden for an adult
  });
});

describe("checkboxes and documents", () => {
  const definition = () =>
    sampleRuntime({
      schema: {
        type: "object",
        properties: {
          groups: { type: "array", title: "Target groups", items: { type: "string", enum: ["agyw", "ovc", "plhiv"] }, uniqueItems: true },
          plan: { type: "object", title: "Work plan" },
        },
      },
      ui: {
        layout: { type: "grid", columns: 12, gap: 4 },
        steps: [],
        fields: [
          {
            name: "groups",
            component: "multiselect",
            options: [
              { value: "agyw", label: "AGYW" },
              { value: "ovc", label: "OVC" },
              { value: "plhiv", label: "PLHIV" },
            ],
          },
          { name: "plan", component: "file" },
        ],
      },
      rules: [],
    });

  it("keeps the ticked options in option order and takes a PDF", async () => {
    const { user, onSubmit, client } = setup({}, definition());
    const group = screen.getByRole("group", { name: "Target groups" });
    await user.click(within(group).getByLabelText("PLHIV"));
    await user.click(within(group).getByLabelText("AGYW"));
    await user.click(within(group).getByLabelText("OVC"));
    await user.click(within(group).getByLabelText("OVC"));

    const pdf = new File(["%PDF-1.4"], "plan.pdf", { type: "application/pdf" });
    await user.upload(screen.getByLabelText("Work plan"), pdf);
    await waitFor(() => expect(client.uploadFiles).toHaveBeenCalledWith([pdf]));
    expect(await screen.findByText(/plan\.pdf/)).toBeInTheDocument();
    expect(screen.getByText("PDF")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    const data = onSubmit.mock.calls[0][0];
    expect(data.groups).toEqual(["agyw", "plhiv"]);
    expect(data.plan).toMatchObject({ filename: "plan.pdf", contentType: "application/pdf" });
  });

  it("refuses a file type the field does not accept", async () => {
    const { client } = setup({}, definition());
    const notes = new File(["hello"], "notes.txt", { type: "text/plain" });
    // As a drop would: the browser's file picker filters by `accept` itself.
    fireEvent.change(screen.getByLabelText("Work plan"), { target: { files: [notes] } });
    expect(await screen.findByText("notes.txt is not a file type this field accepts.")).toBeInTheDocument();
    expect(client.uploadFiles).not.toHaveBeenCalled();
  });
});
