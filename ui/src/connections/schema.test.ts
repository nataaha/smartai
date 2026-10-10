import { describe, expect, it } from "vitest";
import { connectionFormSchema, defaultValues, fromConnection, toCreate, toUpdate, type ConnectionFormValues } from "./schema";
import type { HttpConnection } from "./types";

const valid = (patch: (values: ConnectionFormValues) => void = () => {}): ConnectionFormValues => {
  const values = defaultValues();
  values.name = "Patients";
  values.request.url = "https://api.example.org/patients";
  patch(values);
  return values;
};

const errors = (values: ConnectionFormValues) => {
  const result = connectionFormSchema.safeParse(values);
  return result.success ? [] : result.error.issues.map((issue) => issue.path.join("."));
};

describe("connection form schema", () => {
  it("accepts a minimal connection and builds the API body", () => {
    const body = toCreate(connectionFormSchema.parse(valid((v) => {
      v.request.params = [{ key: "status", value: "open" }, { key: "", value: "ignored" }];
      v.auth = { type: "bearer", username: "", key_name: "X-API-Key", key_location: "header" };
      v.secret = "tok";
      v.response.records_path = "data";
    })));
    expect(body.spec.request.params).toEqual({ status: "open" });
    expect(body.spec.request.body).toBeNull();
    expect(body.spec.request.timeout).toBeNull();
    expect(body.spec.response).toEqual({ records_path: "data", record_key: null, version_field: null });
    expect(body.spec.mapping).toBeNull();
    expect(body.secret).toBe("tok");
    expect(body.interval_minutes).toBe(60);
  });

  it("drops the secret for unauthenticated sources and keeps it on update when left empty", () => {
    expect(toCreate(connectionFormSchema.parse(valid((v) => (v.secret = "x")))).secret).toBeNull();
    const update = toUpdate(connectionFormSchema.parse(valid((v) => (v.auth.type = "bearer"))));
    expect("secret" in update).toBe(false);
    expect("active" in update).toBe(false);
  });

  it("checks what each option needs", () => {
    expect(errors(valid((v) => (v.request.url = "ftp://x")))).toContain("request.url");
    expect(errors(valid((v) => { v.request.method = "POST"; v.request.body = "{nope"; }))).toContain("request.body");
    expect(errors(valid((v) => (v.auth.type = "basic")))).toContain("auth.username");
    expect(errors(valid((v) => (v.pagination.type = "cursor")))).toContain("pagination.cursor_path");
    expect(errors(valid((v) => (v.incremental.mode = "record_field")))).toContain("incremental.field");
  });

  it("validates the typed view", () => {
    const mapped = (patch: (v: ConnectionFormValues) => void) =>
      valid((v) => {
        v.mapping_enabled = true;
        v.mapping = { table: "patients", columns: [{ name: "id", type: "Int64", path: "" }] };
        patch(v);
      });
    expect(errors(mapped(() => {}))).toEqual([]);
    expect(errors(mapped((v) => (v.mapping.table = "bad name")))).toContain("mapping.table");
    expect(errors(mapped((v) => (v.mapping.columns[0].name = "_x")))).toContain("mapping.columns.0.name");

    const spec = toCreate(connectionFormSchema.parse(mapped(() => {}))).spec;
    expect(spec.mapping).toEqual({ table: "patients", columns: [{ name: "id", type: "Int64", path: null }], order_by: [] });
  });

  it("sends the target table, usage and live lookup", () => {
    const body = toCreate(
      connectionFormSchema.parse(
        valid((v) => {
          v.usage = "both";
          v.search_index = true;
          v.target = { ...v.target, table: "metadata", resource: "facilities", fields: { ...v.target.fields, name: "title" } };
          v.lookup_enabled = true;
          v.lookup = { ...v.lookup, search_param: "search", id_param: "uid", value_field: "uid", label_field: "title" };
        }),
      ),
    );
    expect(body.usage).toBe("both");
    expect(body.search_index).toBe(true);
    expect(body.spec.target).toEqual({
      table: "metadata",
      resource: "facilities",
      fields: { name: "title", code: null, parent: null, item: null, location: null, period: null, value: null, occurred_at: null },
    });
    expect(body.spec.lookup).toMatchObject({ search_param: "search", id_param: "uid", value_field: "uid", url: null });
  });

  it("checks usage against the lookup and the index", () => {
    expect(errors(valid((v) => (v.usage = "forms")))).toContain("usage");
    expect(errors(valid((v) => (v.search_index = true)))).toContain("search_index"); // data, not metadata
    expect(errors(valid((v) => { v.lookup_enabled = true; v.lookup.url = "ftp://x"; }))).toContain("lookup.url");
  });

  it("round-trips a saved connection", () => {
    const body = toCreate(connectionFormSchema.parse(valid((v) => {
      v.request.method = "POST";
      v.request.body = '{"since": "{{watermark}}"}';
      v.request.headers = [{ key: "Accept", value: "application/json" }];
      v.pagination.type = "next_link";
      v.incremental = { mode: "fetch_time", param: "since", field: "", format: "epoch", overlap_seconds: 60, initial_value: "" };
    })));
    const saved: HttpConnection = {
      id: "c1",
      type: "http",
      name: body.name,
      spec: body.spec,
      usage: "pull",
      source_id: "c1",
      search_index: false,
      capabilities: ["pull", "data"],
      resources: ["records"],
      has_secret: false,
      interval_minutes: 60,
      status: "stopped",
      created_at: "2026-10-02T00:00:00Z",
      updated_at: "2026-10-02T00:00:00Z",
    };
    const values = fromConnection(saved);
    expect(values.active).toBe(false);
    expect(values.request.headers).toEqual([{ key: "Accept", value: "application/json" }]);
    expect(toCreate(connectionFormSchema.parse(values)).spec).toEqual(body.spec);
  });
});
