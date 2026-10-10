import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import {
  ConnectionsProvider,
  type ConnectionCapabilities,
  type ConnectionCreate,
  type ConnectionsClient,
  type ConnectionSpec,
  type ConnectionTest,
  type FhirSpec,
} from "../../connections";
import { ConnectionEditorPage } from "./ConnectionEditor";
import { ConnectionListPage } from "./ConnectionList";

const ALL: ConnectionCapabilities = { view: true, create: true, update: true, delete: true, run: true, manage_all_organizations: false };
const NONE: ConnectionCapabilities = { view: false, create: false, update: false, delete: false, run: false, manage_all_organizations: false };

function fakeClient(capabilities: ConnectionCapabilities) {
  return {
    getMe: vi.fn(async () => ({ organization: "moh", capabilities })),
    list: vi.fn(async () => []),
    get: vi.fn(),
    create: vi.fn(async (body: ConnectionCreate) => ({ id: "new-id", ...body })),
    update: vi.fn(),
    remove: vi.fn(),
    start: vi.fn(),
    stop: vi.fn(),
    runNow: vi.fn(),
    backfill: vi.fn(),
    runs: vi.fn(async () => []),
    test: vi.fn(async (_body: ConnectionTest) => ({
      ok: true,
      status_code: 200,
      url: "https://api.example.org/patients",
      records: 1,
      sample: [{ id: 7, name: "Ada" }],
      mapped: [],
    })),
  };
}

function setup(ui: React.ReactNode, capabilities = ALL) {
  const client = fakeClient(capabilities);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <ConnectionsProvider client={client as unknown as ConnectionsClient}>{ui}</ConnectionsProvider>
    </QueryClientProvider>,
  );
  return { client, user: userEvent.setup() };
}

describe("connections UI", () => {
  it("hides everything from users without workflow permissions", async () => {
    setup(<ConnectionListPage />, NONE);
    expect(await screen.findByText("You can't see connections")).toBeInTheDocument();
  });

  it("offers creation only with workflow:create", async () => {
    setup(<ConnectionListPage />, { ...NONE, view: true });
    expect(await screen.findByText("No connections yet")).toBeInTheDocument();
    expect(screen.queryByText("New HTTP connection")).not.toBeInTheDocument();
    expect(screen.queryByText("New DHIS2 connection")).not.toBeInTheDocument();

    setup(<ConnectionEditorPage />, { ...NONE, view: true });
    expect(await screen.findByText("You can't create connections")).toBeInTheDocument();
  });

  it("validates, tests and creates a connection with a bearer token", async () => {
    const { client, user } = setup(<ConnectionEditorPage />);
    expect(await screen.findByRole("heading", { name: "New HTTP connection" })).toBeInTheDocument();
    const create = await screen.findByRole("button", { name: "Create HTTP connection" });

    await user.click(create);
    expect(await screen.findByText("Give the connection a name")).toBeInTheDocument();
    expect(client.create).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText("Name"), "Patients");
    await user.type(screen.getByLabelText("URL"), "https://api.example.org/patients");
    await user.selectOptions(screen.getByLabelText("Type"), "bearer");
    await user.type(await screen.findByLabelText("Token"), "s3cret");
    await user.type(screen.getByLabelText("Records path"), "data");

    await user.click(screen.getByRole("button", { name: "Test" }));
    expect(await screen.findByText(/1 record on the first page/)).toBeInTheDocument();
    expect(client.test.mock.calls[0][0]).toMatchObject({ secret: "s3cret", spec: { auth: { type: "bearer" } } });

    await user.click(screen.getByLabelText("Also define a typed view"));
    await user.click(screen.getByRole("button", { name: "Use the sample's fields" }));
    expect(screen.getAllByLabelText("Column name").map((input) => (input as HTMLInputElement).value)).toEqual(["id", "name"]);
    await user.type(screen.getByLabelText("View name"), "patients");

    await user.click(create);
    await waitFor(() => expect(client.create).toHaveBeenCalled());
    const body = client.create.mock.calls[0][0] as ConnectionCreate & { spec: ConnectionSpec };
    expect(body).toMatchObject({ type: "http", name: "Patients", secret: "s3cret", interval_minutes: 60, active: true });
    expect(body.spec.response.records_path).toBe("data");
    expect(body.spec.mapping?.columns).toEqual([
      { name: "id", type: "Nullable(Int64)", path: "id" },
      { name: "name", type: "Nullable(String)", path: "name" },
    ]);
  });

  it("offers every connection type", async () => {
    setup(<ConnectionListPage />);
    expect(await screen.findByRole("link", { name: "Create a DHIS2 connection" })).toHaveAttribute("href", "#/connections/new?type=dhis2");
    expect(screen.getByRole("link", { name: "Create a FHIR connection" })).toHaveAttribute("href", "#/connections/new?type=fhir");
    expect(screen.getByRole("link", { name: "Create an HL7 v2 connection" })).toHaveAttribute("href", "#/connections/new?type=hl7v2");
    expect(screen.getByRole("link", { name: "Create an HTTP connection" })).toHaveAttribute("href", "#/connections/new");
  });

  it("creates a preconfigured DHIS2 connection", async () => {
    const { client, user } = setup(<ConnectionEditorPage connectionType="dhis2" />);
    const create = await screen.findByRole("button", { name: "Create DHIS2 connection" });
    expect(screen.getByLabelText("Name")).toHaveValue("DHIS2 connection");
    expect(screen.getByLabelText("Aggregate data (minutes)")).toHaveValue(15);
    expect(screen.getByLabelText("Metadata (minutes)")).toHaveValue(360);

    await user.click(create);
    expect(await screen.findByText("The DHIS2 user to sign in as")).toBeInTheDocument();
    expect(client.create).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText("Server URL"), "https://play.dhis2.example.org");
    await user.tab(); // suggests the source id
    expect(screen.getByLabelText("Source id")).toHaveValue("play");
    await user.type(screen.getByLabelText("Username"), "admin");
    await user.type(screen.getByLabelText("Password"), "district");
    await user.type(screen.getByLabelText("Data sets"), "BfMAe6Itzgt, QX4ZTUbOt3a");
    await user.clear(screen.getByLabelText("Tracker (minutes)"));
    await user.type(screen.getByLabelText("Tracker (minutes)"), "0");

    await user.click(create);
    await waitFor(() => expect(client.create).toHaveBeenCalled());
    const body = client.create.mock.calls[0][0];
    expect(body).toMatchObject({ type: "dhis2", name: "DHIS2 connection", secret: "district", active: true });
    expect(body.spec).toMatchObject({
      url: "https://play.dhis2.example.org",
      username: "admin",
      source_id: "play",
      data_sets: ["BfMAe6Itzgt", "QX4ZTUbOt3a"],
      programs: [],
      streams: { data: 15, tracker: 0, metadata: 360 },
    });
    expect(body).not.toHaveProperty("interval_minutes");
  });

  it("creates a FHIR connection with client credentials", async () => {
    const { client, user } = setup(<ConnectionEditorPage connectionType="fhir" />);
    expect(await screen.findByRole("heading", { name: "New FHIR connection" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Base URL"), "https://hapi.example.org/fhir/");
    await user.selectOptions(screen.getByLabelText("Authentication"), "client_credentials");
    await user.click(screen.getByRole("button", { name: "Create FHIR connection" }));
    expect(await screen.findByText("The client id")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Token URL"), "https://auth.example.org/token");
    await user.type(screen.getByLabelText("Client id"), "smartai");
    await user.type(screen.getByLabelText("Client secret"), "s3cret");
    const resources = screen.getByLabelText("Resource types");
    await user.clear(resources);
    await user.type(resources, "Location\nObservation?category=vital-signs");
    await user.selectOptions(screen.getByLabelText("Used for"), "both");
    await user.click(screen.getByRole("button", { name: "Create FHIR connection" }));

    await waitFor(() => expect(client.create).toHaveBeenCalled());
    const body = client.create.mock.calls[0][0] as ConnectionCreate & { spec: FhirSpec };
    expect(body).toMatchObject({ type: "fhir", secret: "s3cret", usage: "both", interval_minutes: 60 });
    expect(body.spec.url).toBe("https://hapi.example.org/fhir");
    expect(body.spec.auth).toMatchObject({ type: "client_credentials", client_id: "smartai", scope: "system/*.read" });
    expect(body.spec.resources).toEqual([
      { type: "Location", params: {}, table: null },
      { type: "Observation", params: { category: "vital-signs" }, table: null },
    ]);
  });

  it("tests an HL7 v2 connection with a pasted message, then creates it", async () => {
    const { client, user } = setup(<ConnectionEditorPage connectionType="hl7v2" />);
    expect(await screen.findByRole("heading", { name: "New HL7 v2 connection" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Sending application (MSH-3)"), "LABSYS");
    await user.type(screen.getByLabelText("Sending facility (MSH-4)"), "GULU-RRH");
    await user.type(screen.getByLabelText("Sample message"), "MSH|^~\\&|LABSYS|GULU-RRH{enter}PID|1||P1");
    await user.click(screen.getByRole("button", { name: "Test" }));
    await waitFor(() => expect(client.test).toHaveBeenCalled());
    const test = client.test.mock.calls[0][0] as ConnectionTest;
    expect(test.type).toBe("hl7v2");
    expect(test.sample_message).toBe("MSH|^~\\&|LABSYS|GULU-RRH\rPID|1||P1"); // segments end in CR

    await user.click(screen.getByRole("button", { name: "Create HL7 v2 connection" }));
    await waitFor(() => expect(client.create).toHaveBeenCalled());
    expect(client.create.mock.calls[0][0]).toMatchObject({
      type: "hl7v2",
      spec: { sending_application: "LABSYS", sending_facility: "GULU-RRH", allowed_peers: [], message_types: [] },
    });
  });
});
