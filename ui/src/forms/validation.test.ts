import { describe, expect, it } from "vitest";
import { applyRules, calculationOrder, clean } from "./rules";
import { sampleRuntime } from "./testing";
import type { FormValues, Rule } from "./types";
import { validateForm } from "./validation";
import { zodFromJsonSchema } from "./zodFromJsonSchema";

const PHOTO = { id: "f1", filename: "p.png", contentType: "image/png", size: 1 };
const VALID: FormValues = {
  firstName: "Ada", lastName: "Okello", dateOfBirth: "1990-05-17", age: 36, country: "KE", fee: 50000, discount: 5000,
};
const runtime = sampleRuntime();
const errorsFor = (data: FormValues, strict = true, previous?: FormValues) =>
  validateForm(runtime, data, { strict, previous }).errors;

describe("applyRules", () => {
  it("recomputes calculated fields whatever they held", () => {
    const { data } = applyRules(runtime.rules, { ...VALID, amountDue: 1, fullName: "Mallory" });
    expect(data.amountDue).toBe(45000);
    expect(data.fullName).toBe("Ada Okello");
  });

  it("leaves a calculation empty while an input is missing", () => {
    expect(applyRules(runtime.rules, { firstName: "Ada", amountDue: 7 }).data).toEqual({ firstName: "Ada" });
  });

  it("removes hidden fields and brings them back when the condition holds", () => {
    const adult = { ...VALID, hasGuardian: true, guardianName: "Sam", district: "Gulu" };
    const hiddenForAdult = applyRules(runtime.rules, adult);
    expect([...hiddenForAdult.hidden].sort()).toEqual(["district", "guardianName", "hasGuardian"]);
    expect(hiddenForAdult.data).not.toHaveProperty("guardianName");

    const child = applyRules(runtime.rules, { ...adult, age: 9, country: "UG" });
    expect(child.hidden.size).toBe(0);
    expect(child.data).toMatchObject({ district: "Gulu", guardianName: "Sam" });
  });

  it("applies defaults only to untouched fields and reports suggestions", () => {
    const rules: Rule[] = [
      { id: "d", type: "calculation", mode: "default", target: "discount", expression: 100 },
      { id: "s", type: "calculation", mode: "suggested", target: "fee", expression: { add: [{ field: "discount" }, 1] } },
    ];
    expect(applyRules(rules, {})).toMatchObject({ data: { discount: 100 }, suggestions: { fee: 101 } });
    expect(applyRules(rules, { discount: 7, fee: 8 })).toMatchObject({ data: { discount: 7, fee: 8 }, suggestions: {} });
    expect(applyRules(rules, {}, { dirty: new Set(["discount"]) }).data).toEqual({});
    expect(applyRules(rules, {}, { previous: { discount: 7 } }).data).toEqual({});
  });

  it("orders chained calculations and drops empty inputs", () => {
    const rules: Rule[] = [
      { id: "t", type: "calculation", target: "total", expression: { add: [{ field: "subtotal" }, { field: "tax" }] } },
      { id: "x", type: "calculation", target: "tax", expression: { multiply: [{ field: "subtotal" }, 0.5] } },
      { id: "s", type: "calculation", target: "subtotal", expression: { multiply: [{ field: "quantity" }, { field: "price" }] } },
    ];
    expect(calculationOrder(rules).map((rule) => rule.target)).toEqual(["subtotal", "tax", "total"]);
    expect(applyRules(rules, { quantity: 2, price: 10 }).data).toMatchObject({ subtotal: 20, tax: 10, total: 30 });
    expect(clean({ a: "", b: null, c: [{ d: "", e: 0 }], f: false })).toEqual({ c: [{ e: 0 }], f: false });
  });
});

describe("validateForm", () => {
  it("reports the same errors, with the same messages, as the server", () => {
    const errors = errorsFor({
      firstName: "A", age: -1, dateOfBirth: "yesterday", sex: "x",
      contacts: [{ name: "Sam", phone: "abc" }, { phone: "+256700000000" }],
    });
    expect(errors).toMatchObject({
      firstName: "Must be at least 2 characters.",
      age: "Must be at least 0.",
      dateOfBirth: "Not a valid date.",
      sex: "Not one of the allowed values.",
      "contacts.0.phone": "Not in the expected format.",
      "contacts.1.name": "This field is required.",
      lastName: "This field is required.",
      country: "This field is required.",
      photo: "This field is required.",
    });
  });

  it("accepts a complete form and an empty draft", () => {
    expect(errorsFor({ ...VALID, photo: PHOTO })).toEqual({});
    expect(errorsFor({}, false)).toEqual({});
    expect(errorsFor({ firstName: "", age: "old" as never, contacts: [{}] }, false)).toEqual({
      age: "Must be of type integer.",
    });
    expect(errorsFor({ ...VALID, photo: PHOTO, age: 1.5 })).toEqual({ age: "Must be of type integer." });
  });

  it("applies validation rules when their condition holds", () => {
    const child = { ...VALID, photo: PHOTO, age: 9, hasGuardian: true };
    expect(errorsFor(child)).toEqual({ guardianName: "Enter the guardian's name." });
    expect(errorsFor({ ...child, guardianName: "Sam" })).toEqual({});
    expect(errorsFor({ ...VALID, photo: PHOTO, discount: 60000 })).toEqual({
      discount: "The discount cannot be more than the fee.",
    });
  });

  it("does not require a hidden field", () => {
    const schema = { ...runtime.schema, required: [...(runtime.schema.required ?? []), "district"] };
    const check = (data: FormValues) => validateForm({ ...runtime, schema }, data).errors;
    expect(check({ ...VALID, photo: PHOTO })).toEqual({});
    expect(check({ ...VALID, photo: PHOTO, country: "UG" })).toEqual({ district: "This field is required." });
  });
});

describe("zodFromJsonSchema", () => {
  it("handles nullable types, bounds and unknown keywords", () => {
    const schema = zodFromJsonSchema({
      type: "object",
      properties: {
        note: { type: ["string", "null"], maxLength: 3 },
        score: { type: "number", exclusiveMinimum: 0, exclusiveMaximum: 10 },
        tags: { type: "array", items: { type: "string" }, minItems: 1 },
        when: { type: "string", format: "date-time" },
        anything: { "x-custom": true },
      },
      required: ["score"],
    });
    expect(schema.safeParse({ note: null, score: 5, tags: ["a"], when: "2026-09-30T10:00:00Z", anything: { a: 1 }, extra: 1 }).success).toBe(true);
    const failed = schema.safeParse({ note: "long!", score: 10, tags: [], when: "soon" });
    expect(failed.success).toBe(false);
    expect(failed.error?.issues.map((issue) => issue.path.join("."))).toEqual(
      expect.arrayContaining(["note", "score", "tags", "when"]),
    );
    expect(schema.safeParse({}).error?.issues[0]).toMatchObject({ path: ["score"], message: "This field is required." });
    expect(zodFromJsonSchema({ type: "string", format: "date" }).safeParse("2026-02-30").success).toBe(false);
  });
});
