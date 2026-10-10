/**
 * Client-side validation of form data: rules applied, then the Zod schema generated
 * from the form's JSON Schema, then the validation rules. For the user's benefit
 * only — FastAPI validates the same data again and its answer is authoritative.
 */
import { zodResolver } from "@hookform/resolvers/zod";
import type { FieldError, FieldErrors as RhfErrors, Resolver } from "react-hook-form";
import { applyRules, validateRules, type RuleOptions } from "./rules";
import type { FormValues, RuntimeForm } from "./types";
import { zodFromJsonSchema } from "./zodFromJsonSchema";

export type Validation = { data: FormValues; hidden: Set<string>; errors: Record<string, string> };

/**
 * Validate `values` outside React Hook Form. `strict: false` is a draft save:
 * types and formats are checked, but nothing is required and the rules wait.
 */
export function validateForm(
  runtime: Pick<RuntimeForm, "schema" | "rules">,
  values: FormValues,
  options: RuleOptions & { strict?: boolean } = {},
): Validation {
  const strict = options.strict ?? true;
  const { data, hidden } = applyRules(runtime.rules, values, options);
  const errors: Record<string, string> = {};
  const parsed = zodFromJsonSchema(runtime.schema, { strict, hidden }).safeParse(data);
  if (!parsed.success) {
    for (const issue of parsed.error.issues) errors[issue.path.join(".") || "_form"] ??= issue.message;
  }
  if (strict) {
    for (const [path, message] of Object.entries(validateRules(runtime.rules, data, hidden, options))) {
      errors[path] ??= message;
    }
  }
  return { data, hidden, errors };
}

function setNested(target: Record<string, unknown>, path: string, error: FieldError): void {
  const parts = path.split(".");
  let node = target;
  parts.forEach((part, index) => {
    if (index === parts.length - 1) {
      node[part] ??= error;
    } else {
      node[part] ??= /^\d+$/.test(parts[index + 1]) ? [] : {};
      node = node[part] as Record<string, unknown>;
    }
  });
}

/**
 * The React Hook Form resolver for a runtime form. On success the form's values
 * are the data as it will be sent: cleaned, calculated, hidden fields removed.
 */
export function createFormResolver(
  runtime: Pick<RuntimeForm, "schema" | "rules">,
  getOptions: () => RuleOptions,
): Resolver<FormValues> {
  return async (values, context, resolverOptions) => {
    const options = getOptions();
    const { data, hidden } = applyRules(runtime.rules, values, options);
    const schema = zodFromJsonSchema(runtime.schema, { strict: true, hidden });
    const result = await zodResolver(schema)(data, context, resolverOptions as never);
    const errors = { ...(result.errors as Record<string, unknown>) };
    for (const [path, message] of Object.entries(validateRules(runtime.rules, data, hidden, options))) {
      setNested(errors, path, { type: "rule", message });
    }
    if (Object.keys(errors).length) return { values: {}, errors: errors as RhfErrors<FormValues> };
    return { values: data, errors: {} };
  };
}
