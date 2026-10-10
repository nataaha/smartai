import { describe, expect, it } from "vitest";
import {
  fhirDefaultValues,
  fhirFormSchema,
  fromFhirConnection,
  parseResourceLine,
  resourceLine,
  tableOf,
  toFhirCreate,
  toFhirUpdate,
  type FhirFormValues,
} from "./fhir";
import type { FhirConnection, FhirSpec } from "./types";

const valid = (patch: (v: FhirFormValues) => void = () => {}) => {
  const values = { ...fhirDefaultValues(), url: "https://hapi.example.org/fhir" };
  patch(values);
  return values;
};
const errors = (values: FhirFormValues) => {
  const result = fhirFormSchema.safeParse(values);
  return result.success ? [] : result.error.issues.map((issue) => issue.path.join("."));
};

describe("FHIR connection form", () => {
  it("reads resource lines", () => {
    expect(parseResourceLine("metadata:Patient?active=true&_sort=name")).toEqual({
      type: "Patient",
      params: { active: "true", _sort: "name" },
      table: "metadata",
    });
    expect(parseResourceLine("observation")).toMatch(/not ResourceType/);
    expect(parseResourceLine("Patient?_count=10")).toMatch(/_count is set by the connection/);
    expect(resourceLine({ type: "Observation", params: { category: "laboratory" }, table: null })).toBe(
      "Observation?category=laboratory",
    );
    expect(tableOf({ type: "Location", params: {} })).toBe("metadata");
    expect(tableOf({ type: "Encounter", params: {} })).toBe("data");
  });

  it("validates what each option needs", () => {
    expect(errors(valid())).toEqual([]);
    expect(errors(valid((v) => (v.url = "fhir.example.org")))).toContain("url");
    expect(errors(valid((v) => (v.resources = "Patient\nPatient")))).toContain("resources");
    expect(errors(valid((v) => (v.resources = "")))).toContain("resources");
    expect(errors(valid((v) => (v.auth_type = "basic")))).toContain("username");
    expect(errors(valid((v) => (v.auth_type = "client_credentials")))).toEqual(expect.arrayContaining(["client_id", "token_url"]));
    expect(errors(valid((v) => { v.search_index = true; v.resources = "Patient"; }))).toContain("search_index");
  });

  it("round-trips a saved connection and keeps the stored secret on update", () => {
    const body = toFhirCreate(fhirFormSchema.parse(valid((v) => {
      v.auth_type = "bearer";
      v.secret = "t0k";
      v.value_sets = "http://example.org/vs/a\n";
      v.resources = "Organization\ndata:Location\nObservation?category=vital-signs";
    })));
    expect(body.secret).toBe("t0k");
    const spec = { ...(body.spec as FhirSpec), headers: { "X-Tenant": "moh" } };
    const saved: FhirConnection = {
      id: "f1", type: "fhir", name: body.name, spec, usage: "pull", source_id: "f1", search_index: false,
      capabilities: ["pull", "data", "metadata", "live_query"], resources: ["Organization"], has_secret: true,
      interval_minutes: 60, status: "active", created_at: "2026-10-08T00:00:00Z", updated_at: "2026-10-08T00:00:00Z",
    };
    const values = fromFhirConnection(saved);
    expect(values.resources).toBe("Organization\ndata:Location\nObservation?category=vital-signs");
    const update = toFhirUpdate(fhirFormSchema.parse(values), saved.spec);
    expect(update).not.toHaveProperty("secret");
    expect(update.spec).toEqual(spec); // headers kept
  });
});
