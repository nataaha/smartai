/**
 * JSON Schema -> Zod, for validating in the browser what the server will validate
 * again against the JSON Schema itself. Covers what form data schemas use; a
 * keyword it does not know is simply not checked here (the server still checks it).
 * Messages match `smartai/server/forms/utils.py`.
 */
import { z } from "zod";
import { deepEqual, isDict } from "./expressions";
import { REQUIRED_MESSAGE } from "./rules";
import type { JsonSchema } from "./types";

export type ZodFromSchemaOptions = {
  /** `false` for saving a draft: nothing is required yet. */
  strict?: boolean;
  /** Top-level fields that are hidden right now, and so not required. */
  hidden?: ReadonlySet<string>;
};

const typeMessage = (type: string) => ({ invalid_type_error: `Must be of type ${type}.`, required_error: REQUIRED_MESSAGE });

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function isDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value);
}

function stringSchema(schema: JsonSchema): z.ZodTypeAny {
  let result = z.string(typeMessage("string"));
  if (schema.minLength !== undefined) result = result.min(schema.minLength, `Must be at least ${schema.minLength} characters.`);
  if (schema.maxLength !== undefined) result = result.max(schema.maxLength, `Must be at most ${schema.maxLength} characters.`);
  if (schema.pattern) {
    try {
      result = result.regex(new RegExp(schema.pattern, "u"), "Not in the expected format.");
    } catch {
      // A pattern JavaScript cannot compile is left to the server.
    }
  }
  if (schema.format === "email") result = result.email("Not a valid email.");
  if (schema.format === "date") return result.refine(isDate, "Not a valid date.");
  if (schema.format === "date-time") {
    return result.refine((value) => !Number.isNaN(Date.parse(value)), "Not a valid date-time.");
  }
  return result;
}

function numberSchema(schema: JsonSchema, integer: boolean): z.ZodTypeAny {
  let result = z.number(typeMessage(integer ? "integer" : "number"));
  if (integer) result = result.int("Must be of type integer.");
  if (schema.minimum !== undefined) result = result.min(schema.minimum, `Must be at least ${schema.minimum}.`);
  if (schema.maximum !== undefined) result = result.max(schema.maximum, `Must be at most ${schema.maximum}.`);
  if (schema.exclusiveMinimum !== undefined) result = result.gt(schema.exclusiveMinimum, `Must be more than ${schema.exclusiveMinimum}.`);
  if (schema.exclusiveMaximum !== undefined) result = result.lt(schema.exclusiveMaximum, `Must be less than ${schema.exclusiveMaximum}.`);
  return result;
}

function arraySchema(schema: JsonSchema, strict: boolean): z.ZodTypeAny {
  let result = z.array(schema.items ? build(schema.items, strict) : z.any(), typeMessage("array"));
  if (schema.minItems !== undefined) result = result.min(schema.minItems, `Add at least ${schema.minItems}.`);
  if (schema.maxItems !== undefined) result = result.max(schema.maxItems, `No more than ${schema.maxItems} allowed.`);
  return result;
}

function objectSchema(schema: JsonSchema, strict: boolean, hidden?: ReadonlySet<string>): z.ZodTypeAny {
  const shape: Record<string, z.ZodTypeAny> = {};
  for (const [name, property] of Object.entries(schema.properties ?? {})) {
    shape[name] = build(property, strict).optional();
  }
  const object = z.object(shape, typeMessage("object")).passthrough();
  const required = strict ? (schema.required ?? []).filter((name) => !hidden?.has(name)) : [];
  if (!required.length) return object;
  return object.superRefine((value, context) => {
    for (const name of required) {
      const item = (value as Record<string, unknown>)[name];
      if (item === undefined || item === null || item === "") {
        context.addIssue({ code: z.ZodIssueCode.custom, path: [name], message: REQUIRED_MESSAGE });
      }
    }
  });
}

function build(schema: JsonSchema, strict: boolean, hidden?: ReadonlySet<string>): z.ZodTypeAny {
  if (!isDict(schema)) return z.any();
  if (Array.isArray(schema.enum)) {
    const allowed = schema.enum;
    return z.any().refine((value) => allowed.some((item) => deepEqual(item, value)), "Not one of the allowed values.");
  }
  if (Array.isArray(schema.type)) {
    const [first, second, ...rest] = schema.type.map((type) => build({ ...schema, type }, strict, hidden));
    if (!first) return z.any();
    return second ? z.union([first, second, ...rest]) : first;
  }
  switch (schema.type) {
    case "string":
      return stringSchema(schema);
    case "number":
      return numberSchema(schema, false);
    case "integer":
      return numberSchema(schema, true);
    case "boolean":
      return z.boolean(typeMessage("boolean"));
    case "null":
      return z.null();
    case "array":
      return arraySchema(schema, strict);
    case "object":
      return objectSchema(schema, strict, hidden);
    default:
      return schema.properties ? objectSchema(schema, strict, hidden) : z.any();
  }
}

export function zodFromJsonSchema(schema: JsonSchema, options: ZodFromSchemaOptions = {}): z.ZodTypeAny {
  return build(schema, options.strict ?? true, options.hidden);
}
