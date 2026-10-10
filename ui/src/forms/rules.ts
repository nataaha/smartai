/**
 * The rule pass: calculations, visibility and validation rules over form data.
 * Mirrors `apply_rules` / `validate_data` in `smartai/server/forms/utils.py` — the
 * client runs it for immediate feedback, the server's run is the one that counts.
 */
import {
  deepEqual,
  dependencies,
  evaluate,
  getPath,
  isDict,
  isEmpty,
  topologicalOrder,
  truthy,
  type EvalContext,
} from "./expressions";
import type { FormValues, Rule } from "./types";

export const REQUIRED_MESSAGE = "This field is required.";
export const INVALID_MESSAGE = "This value is not valid.";

/** Hiding a field can change a calculation, which can change what is hidden. */
const MAX_RULE_PASSES = 5;

export type RuleOptions = {
  /** The data as last saved — what `{"source": "previous"}` reads. */
  previous?: FormValues;
  user?: Record<string, unknown>;
  /** Fields the user has edited: a `default` rule leaves those alone. */
  dirty?: ReadonlySet<string>;
};

export type RuleResult = {
  data: FormValues;
  hidden: Set<string>;
  /** Values of `suggested` rules that differ from what the field holds. */
  suggestions: Record<string, unknown>;
};

/** Drop `null`, `undefined` and `""` from objects: an untouched input is an absent value. */
export function clean<T>(value: T): T {
  if (Array.isArray(value)) return value.map(clean) as T;
  if (isDict(value)) {
    const entries = Object.entries(value)
      .filter(([, item]) => item !== null && item !== undefined && item !== "" && !Number.isNaN(item))
      .map(([key, item]) => [key, clean(item)]);
    return Object.fromEntries(entries) as T;
  }
  return value;
}

/** Set `a.b` in nested objects (mutating `data`); an empty value removes the key. */
export function setPath(data: FormValues, path: string, value: unknown): void {
  const parts = path.split(".");
  const leaf = parts.pop() as string;
  let target = data;
  for (const part of parts) {
    if (!isDict(target[part])) {
      if (value === null || value === undefined) return;
      target[part] = {};
    }
    target = target[part] as FormValues;
  }
  if (value === null || value === undefined) delete target[leaf];
  else target[leaf] = value;
}

const active = (rules: Rule[]) => rules.filter((rule) => rule.enabled !== false);
const modeOf = (rule: Rule) => rule.mode ?? "calculated";
const holds = (rule: Rule, context: EvalContext) =>
  rule.when === null || rule.when === undefined || truthy(evaluate(rule.when, context));

/** The `calculated` rules, each after the ones it depends on. */
export function calculationOrder(rules: Rule[]): Rule[] {
  const calculations = active(rules).filter((rule) => rule.type === "calculation" && modeOf(rule) === "calculated");
  const graph = new Map<string, Set<string>>();
  for (const rule of calculations) {
    const reads = graph.get(rule.target) ?? new Set<string>();
    dependencies(rule.expression).forEach((path) => reads.add(path));
    graph.set(rule.target, reads);
  }
  const position = new Map(topologicalOrder(graph).map((target, index) => [target, index]));
  return [...calculations].sort((a, b) => position.get(a.target)! - position.get(b.target)!);
}

export function applyRules(rules: Rule[], input: FormValues, options: RuleOptions = {}): RuleResult {
  const previous = options.previous ?? {};
  const data = clean(structuredClone(input));
  const context: EvalContext = { current: data, previous, initial: previous, user: options.user ?? {} };
  const enabled = active(rules);
  const calculations = calculationOrder(rules);
  const visibility = enabled.filter((rule) => rule.type === "visibility");

  for (const rule of enabled) {
    if (rule.type !== "calculation" || modeOf(rule) !== "default" || options.dirty?.has(rule.target)) continue;
    const untouched = isEmpty(getPath(data, rule.target)) && isEmpty(getPath(previous, rule.target));
    if (untouched && holds(rule, context)) setPath(data, rule.target, evaluate(rule.expression, context));
  }

  let hidden = new Set<string>();
  for (let pass = 0; pass < MAX_RULE_PASSES; pass++) {
    for (const rule of calculations) {
      if (!hidden.has(rule.target) && holds(rule, context)) {
        setPath(data, rule.target, evaluate(rule.expression, context));
      }
    }
    const nowHidden = new Set(visibility.filter((rule) => !holds(rule, context)).map((rule) => rule.target));
    let removed = false;
    for (const target of nowHidden) {
      if (getPath(data, target) !== null) {
        setPath(data, target, null);
        removed = true;
      }
    }
    const settled = !removed && nowHidden.size === hidden.size && [...nowHidden].every((target) => hidden.has(target));
    hidden = nowHidden;
    if (settled) break;
  }

  const suggestions: Record<string, unknown> = {};
  for (const rule of enabled) {
    if (rule.type !== "calculation" || modeOf(rule) !== "suggested" || hidden.has(rule.target)) continue;
    if (!holds(rule, context)) continue;
    const value = evaluate(rule.expression, context);
    if (!isEmpty(value) && !deepEqual(value, getPath(data, rule.target))) suggestions[rule.target] = value;
  }
  return { data, hidden, suggestions };
}

/** Messages of the validation rules that fail, by target field. */
export function validateRules(
  rules: Rule[],
  data: FormValues,
  hidden: ReadonlySet<string>,
  options: RuleOptions = {},
): Record<string, string> {
  const previous = options.previous ?? {};
  const context: EvalContext = { current: data, previous, initial: previous, user: options.user ?? {} };
  const errors: Record<string, string> = {};
  for (const rule of active(rules)) {
    if (rule.type !== "validation" || hidden.has(rule.target) || !holds(rule, context)) continue;
    const test = rule.rule ?? rule.expression;
    const required = isDict(test) && "required" in test;
    const failed = required
      ? Boolean(test.required) && isEmpty(getPath(data, rule.target))
      : !truthy(evaluate(test, context));
    if (failed) errors[rule.target] ??= rule.message || (required ? REQUIRED_MESSAGE : INVALID_MESSAGE);
  }
  return errors;
}
