/**
 * The form expression language — the same one `smartai/server/forms/expressions.py`
 * evaluates. Both run the cases in `smartai/server/forms/spec/expression_cases.json`.
 *
 * Expressions are JSON, never code. Missing values are `null`; arithmetic on a
 * missing or non-numeric operand gives `null` instead of failing.
 */
import type { Expression } from "./types";

export type EvalContext = {
  current: Record<string, unknown>;
  previous?: Record<string, unknown>;
  initial?: Record<string, unknown>;
  user?: Record<string, unknown>;
};

export class ExpressionError extends Error {}
export class ExpressionCycleError extends ExpressionError {}

type Dict = Record<string, unknown>;

const SOURCES = ["current", "previous", "initial", "user"] as const;
const ALIASES: Record<string, string> = { equals: "eq", notEquals: "ne", neq: "ne", notIn: "nin" };
const COMPARISONS = ["eq", "ne", "gt", "gte", "lt", "lte", "in", "nin", "contains", "empty", "notEmpty"];
const VARIADIC = ["add", "subtract", "multiply", "divide", "mod", "min", "max"];
const UNARY = ["ceil", "floor", "abs"];
const LOGIC: [string, "all" | "any"][] = [["all", "all"], ["and", "all"], ["any", "any"], ["or", "any"]];
const NUMERIC = /^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$/;

const canonical = (operator: string) => ALIASES[operator] ?? operator;

export function isDict(value: unknown): value is Dict {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `a.b.0.c` inside nested objects/arrays; `null` when any step is missing. */
export function getPath(data: unknown, path: string): unknown {
  let value = data;
  for (const part of path.split(".")) {
    if (isDict(value)) value = value[part];
    else if (Array.isArray(value) && /^\d+$/.test(part) && Number(part) < value.length) value = value[Number(part)];
    else return null;
  }
  return value ?? null;
}

export function isEmpty(value: unknown): boolean {
  if (value === null || value === undefined || value === "") return true;
  if (Array.isArray(value)) return value.length === 0;
  return isDict(value) && Object.keys(value).length === 0;
}

/** False for null, false, 0, "" and empty lists/objects — not JavaScript's rules. */
export function truthy(value: unknown): boolean {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0 && !Number.isNaN(value);
  return !isEmpty(value);
}

function toNumber(value: unknown): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string" && NUMERIC.test(value)) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

const finite = (value: number): number | null => (Number.isFinite(value) ? value : null);

export function deepEqual(left: unknown, right: unknown): boolean {
  left = left ?? null;
  right = right ?? null;
  if (Array.isArray(left) && Array.isArray(right)) {
    return left.length === right.length && left.every((item, index) => deepEqual(item, right[index]));
  }
  if (isDict(left) && isDict(right)) {
    const keys = Object.keys(left);
    return keys.length === Object.keys(right).length && keys.every((key) => key in right && deepEqual(left[key], right[key]));
  }
  return left === right;
}

function ordered(left: unknown, right: unknown, test: (a: never, b: never) => boolean): boolean {
  const sameKind =
    (typeof left === "number" && typeof right === "number") || (typeof left === "string" && typeof right === "string");
  return sameKind && test(left as never, right as never);
}

function compare(operator: string, left: unknown, right: unknown): boolean {
  switch (canonical(operator)) {
    case "eq":
      return deepEqual(left, right);
    case "ne":
      return !deepEqual(left, right);
    case "gt":
      return ordered(left, right, (a, b) => a > b);
    case "gte":
      return ordered(left, right, (a, b) => a >= b);
    case "lt":
      return ordered(left, right, (a, b) => a < b);
    case "lte":
      return ordered(left, right, (a, b) => a <= b);
    case "in":
      return Array.isArray(right) && right.some((item) => deepEqual(left, item));
    case "nin":
      return !(Array.isArray(right) && right.some((item) => deepEqual(left, item)));
    case "contains":
      if (typeof left === "string") return typeof right === "string" && left.includes(right);
      return Array.isArray(left) && left.some((item) => deepEqual(item, right));
    case "empty":
      // `{"empty": false}` asks for the opposite; the bare operator form means "is empty".
      return right === null || right === undefined || truthy(right) ? isEmpty(left) : !isEmpty(left);
    case "notEmpty":
      return !isEmpty(left);
    default:
      throw new ExpressionError(`unknown comparison operator: ${operator}`);
  }
}

function text(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : "";
  return String(value);
}

/** Half away from zero, so ties round the same way as on the server. */
function round(value: number, digits: number): number {
  const factor = 10 ** Math.trunc(digits);
  return (Math.sign(value) * Math.floor(Math.abs(value) * factor + 0.5)) / factor || 0;
}

const args = (raw: unknown): unknown[] => (Array.isArray(raw) ? raw : [raw]);

function arithmetic(name: string, values: unknown[]): number | null {
  const numbers = values.map(toNumber);
  if (name === "min" || name === "max") {
    const present = numbers.filter((n): n is number => n !== null);
    if (!present.length) return null;
    return name === "min" ? Math.min(...present) : Math.max(...present);
  }
  if (!numbers.length || numbers.some((n) => n === null)) return null;
  let result = numbers[0] as number;
  for (const operand of numbers.slice(1) as number[]) {
    if (name === "add") result += operand;
    else if (name === "subtract") result -= operand;
    else if (name === "multiply") result *= operand;
    else if (operand === 0) return null;
    else if (name === "divide") result /= operand;
    else result %= operand;
  }
  return finite(result);
}

function sourceOf(expression: Dict): (typeof SOURCES)[number] {
  const source = (expression.source || (expression.previous === true ? "previous" : "current")) as string;
  if (!(SOURCES as readonly string[]).includes(source)) throw new ExpressionError(`unknown field source: ${source}`);
  return source as (typeof SOURCES)[number];
}

function ifBranch(expression: Dict): Dict {
  const branch = expression.if;
  if (!isDict(branch) || !("condition" in branch)) {
    throw new ExpressionError('"if" needs {"condition", "then", "else"}');
  }
  return branch;
}

/** The value of `expression` against `context`. */
export function evaluate(expression: Expression, context: EvalContext): unknown {
  if (Array.isArray(expression)) return expression.map((item) => evaluate(item, context));
  if (!isDict(expression)) return expression ?? null;
  if ("literal" in expression) return expression.literal;

  for (const [key, kind] of LOGIC) {
    if (key in expression) {
      const items = args(expression[key]);
      const test = (item: unknown) => truthy(evaluate(item, context));
      return kind === "all" ? items.every(test) : items.some(test);
    }
  }
  if ("not" in expression) return !truthy(evaluate(expression.not, context));

  if ("if" in expression) {
    const branch = ifBranch(expression);
    return evaluate(truthy(evaluate(branch.condition, context)) ? branch.then : branch.else, context);
  }

  if ("field" in expression) {
    const value = getPath(context[sourceOf(expression)] ?? {}, String(expression.field));
    if ("operator" in expression) {
      return compare(String(expression.operator), value, evaluate(expression.value, context));
    }
    const shorthand = Object.keys(expression).filter((key) => COMPARISONS.includes(canonical(key)));
    if (shorthand.length) return shorthand.every((key) => compare(key, value, evaluate(expression[key], context)));
    return value;
  }

  if ("operator" in expression) {
    return compare(String(expression.operator), evaluate(expression.left, context), evaluate(expression.right, context));
  }

  for (const name of VARIADIC) {
    if (name in expression) return arithmetic(name, args(expression[name]).map((item) => evaluate(item, context)));
  }
  if ("round" in expression) {
    const [value, digits] = args(expression.round).map((item) => toNumber(evaluate(item, context)));
    if (value === null || value === undefined) return null;
    return finite(round(value, digits ?? 0));
  }
  for (const name of UNARY) {
    if (name in expression) {
      const value = toNumber(evaluate(args(expression[name])[0], context));
      if (value === null) return null;
      return (name === "ceil" ? Math.ceil(value) : name === "floor" ? Math.floor(value) : Math.abs(value)) || 0;
    }
  }
  if ("concat" in expression) {
    return args(expression.concat).map((item) => text(evaluate(item, context))).join("");
  }
  throw new ExpressionError(`unknown expression: ${Object.keys(expression).sort().join(", ")}`);
}

/** Throws `ExpressionError` unless every part of `expression` is in the language. */
export function check(expression: Expression): void {
  if (Array.isArray(expression)) return expression.forEach(check);
  if (!isDict(expression) || "literal" in expression) return;
  if ("if" in expression) {
    const branch = ifBranch(expression);
    return [branch.condition, branch.then, branch.else].forEach(check);
  }
  const known = [...LOGIC.map(([key]) => key), "not", "field", "operator", ...VARIADIC, "round", ...UNARY, "concat"];
  if (!known.some((key) => key in expression)) {
    throw new ExpressionError(`unknown expression: ${Object.keys(expression).sort().join(", ")}`);
  }
  if ("field" in expression) sourceOf(expression);
  if ("operator" in expression && !COMPARISONS.includes(canonical(String(expression.operator)))) {
    throw new ExpressionError(`unknown comparison operator: ${expression.operator}`);
  }
  for (const [key, value] of Object.entries(expression)) {
    if (!["field", "source", "operator", "previous"].includes(key)) check(value);
  }
}

/** Paths of the *current* fields `expression` reads. */
export function dependencies(expression: Expression): Set<string> {
  const found = new Set<string>();
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) return node.forEach(walk);
    if (!isDict(node) || "literal" in node) return;
    if ("field" in node && sourceOf(node) === "current") found.add(String(node.field));
    for (const [key, value] of Object.entries(node)) {
      if (!["field", "source", "operator", "previous"].includes(key)) walk(value);
    }
  };
  walk(expression);
  return found;
}

/**
 * Order the targets of `graph` (target -> fields it reads) so each comes after the
 * targets it depends on. Throws `ExpressionCycleError` naming the loop.
 */
export function topologicalOrder(graph: Map<string, Set<string>>): string[] {
  const order: string[] = [];
  const done = new Set<string>();
  const trail: string[] = [];
  const visit = (target: string): void => {
    if (done.has(target)) return;
    if (trail.includes(target)) {
      const loop = [...trail.slice(trail.indexOf(target)), target];
      throw new ExpressionCycleError(`Circular calculation dependency: ${loop.join(" → ")}`);
    }
    trail.push(target);
    for (const dependency of [...(graph.get(target) ?? [])].sort()) {
      const candidate = [dependency, dependency.split(".")[0]].find((name) => graph.has(name));
      if (candidate) visit(candidate);
    }
    trail.pop();
    done.add(target);
    order.push(target);
  };
  for (const target of graph.keys()) visit(target);
  return order;
}
