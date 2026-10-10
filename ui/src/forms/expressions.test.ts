import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  check,
  dependencies,
  evaluate,
  ExpressionCycleError,
  ExpressionError,
  topologicalOrder,
  type EvalContext,
} from "./expressions";

// The same cases the Python evaluator runs (tests/test_forms_expressions.py).
const spec = JSON.parse(
  readFileSync(resolve(__dirname, "../../../smartai/server/forms/spec/expression_cases.json"), "utf8"),
) as {
  context: EvalContext;
  cases: { name: string; expression: unknown; expected: unknown }[];
  errors: { name: string; expression: unknown }[];
  dependencies: { expression: unknown; expected: string[] }[];
};

describe("expression conformance", () => {
  it.each(spec.cases)("$name", ({ expression, expected }) => {
    const result = evaluate(expression, spec.context);
    expect(result).toEqual(expected);
    expect(JSON.stringify(result)).toBe(JSON.stringify(expected));
    expect(() => check(expression)).not.toThrow();
  });

  it.each(spec.errors)("rejects: $name", ({ expression }) => {
    expect(() => evaluate(expression, spec.context)).toThrow(ExpressionError);
    expect(() => check(expression)).toThrow(ExpressionError);
  });

  it.each(spec.dependencies)("dependencies of $expression", ({ expression, expected }) => {
    expect([...dependencies(expression)].sort()).toEqual(expected);
  });
});

describe("calculation order", () => {
  const graph = (entries: Record<string, string[]>) =>
    new Map(Object.entries(entries).map(([target, reads]) => [target, new Set(reads)]));

  it("puts each calculation after the ones it reads", () => {
    const order = topologicalOrder(graph({ total: ["subtotal", "tax"], tax: ["subtotal"], subtotal: ["quantity", "price"] }));
    expect(order).toEqual(["subtotal", "tax", "total"]);
    expect(topologicalOrder(graph({ label: ["totals.sum"], totals: ["a"] }))).toEqual(["totals", "label"]);
  });

  it("reports a cycle with its path", () => {
    expect(() => topologicalOrder(graph({ A: ["B"], B: ["A"] }))).toThrow(ExpressionCycleError);
    expect(() => topologicalOrder(graph({ A: ["B"], B: ["A"] }))).toThrow("A → B → A");
  });
});
