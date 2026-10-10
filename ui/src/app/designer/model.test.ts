import { describe, expect, it } from "vitest";
import {
  addField,
  addSection,
  addSubform,
  changeColumnKind,
  getColumns,
  newColumn,
  patchSubform,
  removeSubform,
  setColumns,
  setSubformStep,
  subformStep,
  applyPreset,
  changeKind,
  checkSpec,
  fieldName,
  fieldOrder,
  fromAudience,
  fromExpression,
  getField,
  moveField,
  patchField,
  removeField,
  removeSection,
  renameField,
  renameState,
  setLayout,
  setOptions,
  TEMPLATES,
  toAudience,
  toExpression,
  WORKFLOW_PRESETS,
} from "./model";

const blank = () => TEMPLATES.find((t) => t.id === "blank")!.build();
const assessment = () => TEMPLATES.find((t) => t.id === "site-assessment")!.build();

describe("fields", () => {
  it("keeps the schema, required list and ui in step", () => {
    let [spec, name] = addField(blank(), "number");
    spec = patchField(spec, name, { required: true, prop: { minimum: 0 }, ui: { label: "Households" } });
    expect(spec.data.schema.properties?.[name]).toMatchObject({ type: "number", minimum: 0 });
    expect(spec.data.schema.required).toContain(name);
    expect(getField(spec, name)).toMatchObject({ kind: "number", required: true, ui: { label: "Households" } });

    spec = patchField(spec, name, { required: false, prop: { minimum: undefined } });
    expect(spec.data.schema.required).not.toContain(name);
    expect(spec.data.schema.properties?.[name]).not.toHaveProperty("minimum");
  });

  it("names fields from their label without collisions", () => {
    expect(fieldName("Site name", [])).toBe("siteName");
    expect(fieldName("Site name", ["siteName"])).toBe("siteName2");
    expect(fieldName("2nd visit", [])).toBe("f2ndVisit");
  });

  it("keeps a select's enum equal to its options", () => {
    let [spec, name] = addField(blank(), "select");
    spec = setOptions(spec, name, [{ value: "a", label: "A" }, { value: "b", label: "B" }]);
    expect(spec.data.schema.properties?.[name].enum).toEqual(["a", "b"]);
    spec = changeKind(spec, name, "text");
    expect(spec.data.schema.properties?.[name].enum).toBeUndefined();
    expect(getField(spec, name)?.ui.options).toBeUndefined();
  });

  it("renames a field everywhere it is referenced", () => {
    let spec = assessment();
    spec = renameField(spec, "functional", "isFunctional");
    expect(spec.data.schema.properties).toHaveProperty("isFunctional");
    expect(spec.data.schema.properties).not.toHaveProperty("functional");
    expect(spec.data.schema.required).toContain("isFunctional");
    expect(spec.ui.steps[1].fields[0]).toBe("isFunctional");
    expect(getField(spec, "issues")?.ui.visibleWhen).toEqual({ field: "isFunctional", ne: "yes" });
    // Never onto an existing name.
    expect(renameField(spec, "issues", "district")).toBe(spec);
  });

  it("removes a field from every place", () => {
    const spec = removeField(assessment(), "issues");
    expect(spec.data.schema.properties).not.toHaveProperty("issues");
    expect(spec.ui.fields.some((f) => f.name === "issues")).toBe(false);
    expect(spec.ui.steps.flatMap((s) => s.fields)).not.toContain("issues");
  });

  it("moves fields within and across sections", () => {
    let spec = assessment();
    spec = moveField(spec, "visitDate", 1); // last of "site": moves to the top of "condition"
    expect(spec.ui.steps[1].fields[0]).toBe("visitDate");
    spec = moveField(spec, "visitDate", -1);
    expect(spec.ui.steps[0].fields.at(-1)).toBe("visitDate");
    expect(moveField(spec, "siteName", -1)).toBe(spec);
  });
});

describe("layout", () => {
  it("switches between a single page and sections without losing fields", () => {
    const sectioned = assessment();
    const flat = setLayout(sectioned, "grid");
    expect(flat.ui.steps).toEqual([]);
    expect(fieldOrder(flat)).toEqual(fieldOrder(sectioned));
    const again = setLayout(flat, "stepper");
    expect(again.ui.steps).toHaveLength(1);
    expect(again.ui.steps[0].fields).toEqual(fieldOrder(flat));
  });

  it("moves a removed section's fields to its neighbour", () => {
    let spec = addSection(assessment(), "Notes");
    expect(spec.ui.steps.at(-1)?.id).toBe("notes");
    spec = removeSection(spec, "condition");
    expect(spec.ui.steps.map((s) => s.id)).toEqual(["site", "evidence", "notes"]);
    expect(spec.ui.steps[0].fields).toContain("functional");
  });
});

describe("conditions and audiences", () => {
  it("round-trips simple visibility conditions", () => {
    expect(toExpression({ field: "a", op: "filled" })).toEqual({ field: "a", empty: false });
    expect(fromExpression({ field: "a", eq: "x" })).toEqual({ field: "a", op: "eq", value: "x" });
    expect(fromExpression({ all: [{ field: "a", eq: 1 }, { field: "b", eq: 2 }] })).toBe("custom");
    expect(fromExpression(undefined)).toBeNull();
  });

  it("reads and writes who may do something", () => {
    const audience = { roles: ["supervisor"], groups: ["district-managers"], users: [], owner: false };
    const authorization = fromAudience(audience);
    expect(authorization).toEqual({ any: [{ roles: ["supervisor"] }, { groups: ["district-managers"] }] });
    expect(toAudience(authorization)).toEqual(audience);
    expect(toAudience({ any: [{ role: "supervisor" }, { group: "district-managers" }] })).toEqual(audience);
    expect(fromAudience({ roles: [], groups: [], users: [], owner: false })).toBeNull();
    // Conditions on the data are beyond the picker.
    expect(toAudience({ role: "supervisor", expression: { field: "amount", lt: 5 } })).toBeNull();
  });
});

describe("workflow", () => {
  it("renames a state in transitions, initial and editable states", () => {
    const spec = applyPreset(blank(), WORKFLOW_PRESETS[1]);
    const renamed = renameState(spec, "submitted", "In review");
    expect(renamed.workflow.states).toContain("in-review");
    expect(renamed.workflow.transitions.find((t) => t.action === "approve")?.from).toBe("in-review");
    expect(renameState(renamed, "draft", "approved")).toBe(renamed);
  });
});

describe("checks", () => {
  it("flags what the designer must fix before saving", () => {
    const spec = { ...blank(), id: "Bad Id" };
    expect(checkSpec(spec)).toContain("The form id must be lowercase letters, digits, - or _.");
    expect(checkSpec({ ...assessment(), id: "site-assessment" })).toEqual([]);
  });
});

const profile = () => TEMPLATES.find((t) => t.id === "patient-profile")!.build();

describe("sub-forms", () => {
  it("gives each link a step before the summary, titled after it", () => {
    const spec = profile();
    expect(spec.ui.steps.map((step) => step.id)).toEqual(["profile", "lab-requests", "lab-results", "medications", "review"]);
    expect(subformStep(spec, "labRequests")).toMatchObject({ component: "subform", subform: "labRequests", fields: [] });
    expect(checkSpec(spec)).toContain('Sub-form "Lab requests" needs a form.');

    const linked = patchSubform(spec, "labRequests", { form: "lab-request", label: "Tests ordered", columns: ["test"] });
    expect(linked.subforms?.[0]).toMatchObject({ form: "lab-request", label: "Tests ordered", columns: ["test"] });
    expect(subformStep(linked, "labRequests")?.title).toBe("Tests ordered");
    expect(checkSpec(linked)).not.toContain('Sub-form "Tests ordered" needs a form.');
  });

  it("adds, unplaces and removes links", () => {
    let [spec, id] = addSubform(blank(), "medication", "Medications");
    expect(spec.ui.steps).toEqual([]); // a single-page form shows records after its fields
    spec = setLayout(spec, "stepper");
    expect(subformStep(spec, id)).toBeDefined();
    spec = setSubformStep(spec, id, false);
    expect(subformStep(spec, id)).toBeUndefined();
    expect(spec.subforms).toHaveLength(1);
    spec = setSubformStep(spec, id, true);
    spec = removeSubform(spec, id);
    expect(spec.subforms).toEqual([]);
    expect(spec.ui.steps.some((step) => step.component === "subform")).toBe(false);
  });

  it("never adds or moves fields into a sub-form or summary step", () => {
    const [spec, name] = addField(profile(), "text", "lab-results");
    expect(spec.ui.steps.find((step) => step.id === "profile")?.fields).toContain(name);
    const moved = moveField(spec, name, 1);
    expect(moved.ui.steps.find((step) => step.id === "profile")?.fields.at(-1)).toBe(name);
  });

  it("checks that a link to a record names its form", () => {
    const [spec, name] = addField({ ...blank(), id: "lab-result" }, "reference");
    expect(getField(spec, name)).toMatchObject({ kind: "reference", prop: { type: "string", format: "uuid" } });
    expect(checkSpec(spec)).toContain('"Link to record" needs the form it links to.');
    expect(checkSpec(patchField(spec, name, { ui: { props: { form: "lab-request" } } }))).toEqual([]);
  });
});

describe("table columns", () => {
  it("keeps the row schema, required list and ui columns in step", () => {
    const [spec, name] = addField(blank(), "table");
    let columns = getColumns(spec, name);
    expect(columns.map((column) => [column.key, column.kind])).toEqual([["item", "text"], ["quantity", "number"]]);

    const flag = changeColumnKind(newColumn(columns.map((column) => column.key)), "select");
    columns = [{ ...columns[0], required: true }, columns[1], { ...flag, schema: { ...flag.schema, title: "Flag" } }];
    const next = setColumns(spec, name, columns);
    const items = getField(next, name)!.prop.items!;
    expect(items.required).toEqual(["item"]);
    expect(items.properties?.[flag.key]).toMatchObject({ type: "string", enum: ["option-1", "option-2"], title: "Flag" });
    expect(getField(next, name)!.ui.columns?.find((column) => column.name === flag.key)).toMatchObject({
      component: "select",
      options: [{ value: "option-1" }, { value: "option-2" }],
    });
    expect(getColumns(next, name).map((column) => column.kind)).toEqual(["text", "number", "select"]);
    expect(changeColumnKind(columns[0], "reference").ui).toMatchObject({ component: "reference", props: { form: "" } });
  });
});
