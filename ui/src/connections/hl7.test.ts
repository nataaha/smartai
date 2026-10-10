import { describe, expect, it } from "vitest";
import { fromHl7Connection, hl7DefaultValues, hl7FormSchema, toHl7Create, toHl7Update, type Hl7FormValues } from "./hl7";
import type { Hl7Connection, Hl7Spec } from "./types";

const valid = (patch: (v: Hl7FormValues) => void = () => {}) => {
  const values = { ...hl7DefaultValues(), sending_facility: "GULU-RRH" };
  patch(values);
  return values;
};
const errors = (values: Hl7FormValues) => {
  const result = hl7FormSchema.safeParse(values);
  return result.success ? [] : result.error.issues.map((issue) => issue.path.join("."));
};

describe("HL7 v2 connection form", () => {
  it("validates the sender", () => {
    expect(errors(valid())).toEqual([]);
    expect(errors(valid((v) => (v.sending_facility = "")))).toContain("sending_facility");
    expect(errors(valid((v) => (v.allowed_peers = "10.1.0.0/16\nnot an ip")))).toContain("allowed_peers");
    expect(errors(valid((v) => (v.message_types = "ORU-R01")))).toContain("message_types");
    expect(errors(valid((v) => (v.usage = "forms")))).toContain("usage");
  });

  it("round-trips a saved connection", () => {
    const body = toHl7Create(
      hl7FormSchema.parse(valid((v) => {
        v.sending_application = "LABSYS";
        v.allowed_peers = "10.1.0.0/16, 192.168.4.2";
        v.message_types = "oru^r01\nADT";
      })),
    );
    expect(body.spec).toEqual({
      sending_application: "LABSYS",
      sending_facility: "GULU-RRH",
      allowed_peers: ["10.1.0.0/16", "192.168.4.2"],
      message_types: ["ORU^R01", "ADT"],
      store_raw: true,
    });
    const saved: Hl7Connection = {
      id: "h1", type: "hl7v2", name: body.name, spec: body.spec as Hl7Spec, usage: "pull", source_id: "h1",
      search_index: false, capabilities: ["pull", "data", "metadata"], resources: ["Patient"], has_secret: false,
      interval_minutes: 60, status: "active", created_at: "2026-10-08T00:00:00Z", updated_at: "2026-10-08T00:00:00Z",
    };
    expect(toHl7Update(hl7FormSchema.parse(fromHl7Connection(saved))).spec).toEqual(body.spec);
  });
});
