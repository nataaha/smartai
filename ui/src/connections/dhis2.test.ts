import { describe, expect, it } from "vitest";
import {
  dhis2DefaultValues,
  dhis2FormSchema,
  fromDhis2Connection,
  suggestSourceId,
  toDhis2Create,
  toDhis2Update,
  type Dhis2FormValues,
} from "./dhis2";
import type { Dhis2Connection, Dhis2Spec } from "./types";

const valid = (patch: (values: Dhis2FormValues) => void = () => {}): Dhis2FormValues => {
  const values = dhis2DefaultValues();
  values.url = "https://dhis2.example.org";
  values.username = "admin";
  values.source_id = "uganda";
  patch(values);
  return values;
};

const errors = (values: Dhis2FormValues) => {
  const result = dhis2FormSchema.safeParse(values);
  return result.success ? [] : result.error.issues.map((issue) => issue.path.join("."));
};

describe("DHIS2 connection form schema", () => {
  it("comes preconfigured", () => {
    const body = toDhis2Create(dhis2FormSchema.parse(valid((v) => (v.password = "district"))));
    const spec = body.spec as Dhis2Spec;
    expect(body).toMatchObject({ type: "dhis2", name: "DHIS2 connection", secret: "district", active: true });
    expect(spec.streams).toEqual({ data: 15, tracker: 15, metadata: 360 });
    expect(spec.metadata_resources).toContain("organisationUnits");
    expect(spec).toMatchObject({ initial_lookback_days: 30, overlap_seconds: 300, retry: { max_run_attempts: 5 } });
  });

  it("validates the server, user, source id and intervals", () => {
    expect(errors(valid())).toEqual([]);
    expect(errors(valid((v) => (v.url = "dhis2.example.org")))).toEqual(["url"]);
    expect(errors(valid((v) => (v.username = "")))).toEqual(["username"]);
    expect(errors(valid((v) => (v.source_id = "has space")))).toEqual(["source_id"]);
    expect(errors(valid((v) => (v.streams.data = -1)))).toEqual(["streams.data"]);
  });

  it("splits id lists on commas and lines", () => {
    const spec = toDhis2Create(dhis2FormSchema.parse(valid((v) => (v.org_units = "ImspTQPwCqd,\n O6uvpzGd5pu  ")))).spec as Dhis2Spec;
    expect(spec.org_units).toEqual(["ImspTQPwCqd", "O6uvpzGd5pu"]);
  });

  it("suggests a source id from the host", () => {
    expect(suggestSourceId("https://play.dhis2.org/dev")).toBe("play");
    expect(suggestSourceId("not a url")).toBe("");
  });

  it("round-trips a saved connection and keeps the stored password on update", () => {
    const body = toDhis2Create(dhis2FormSchema.parse(valid((v) => (v.programs = "IpHINAT79UW"))));
    const saved: Dhis2Connection = {
      id: "c1",
      type: "dhis2",
      name: body.name,
      spec: body.spec as Dhis2Spec,
      usage: "both",
      source_id: "sl",
      search_index: true,
      capabilities: ["pull", "forms", "data", "metadata", "live_query", "search_index"],
      resources: ["organisationUnits"],
      has_secret: true,
      interval_minutes: 15,
      status: "active",
      created_at: "2026-10-02T00:00:00Z",
      updated_at: "2026-10-02T00:00:00Z",
    };
    const values = fromDhis2Connection(saved);
    expect(values.password).toBe("");
    expect([values.usage, values.search_index]).toEqual(["both", true]);
    const update = toDhis2Update(dhis2FormSchema.parse(values));
    expect(update).not.toHaveProperty("secret");
    expect(update).not.toHaveProperty("type");
    expect(update.spec).toEqual(body.spec);
  });
});
