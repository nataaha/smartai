/**
 * The HL7 v2 connection editor's form model: zod validation for UX (the server
 * validates again) and conversion between the editor's values and the API's
 * `Hl7Spec`. Allowed addresses and message types are edited as lines.
 */
import { z } from "zod";
import type { ConnectionCreate, ConnectionUpdate, Hl7Connection, Hl7Spec } from "./types";

const optionalText = z.string().trim().optional().default("");
const lines = (text: string) =>
  text
    .split(/[\n,]+/)
    .map((line) => line.trim())
    .filter(Boolean);
const NETWORK = /^[0-9A-Fa-f:.]+(\/\d{1,3})?$/;
const MESSAGE_TYPE = /^[A-Z0-9]{3}(\^[A-Z0-9]{3})?$/;

export const hl7FormSchema = z
  .object({
    name: z.string().trim().min(1, "Give the connection a name"),
    description: optionalText,
    usage: z.enum(["pull", "forms", "both"]),
    search_index: z.boolean(),
    active: z.boolean(),
    sending_application: optionalText,
    sending_facility: optionalText,
    allowed_peers: optionalText,
    message_types: optionalText,
    store_raw: z.boolean(),
  })
  .superRefine((values, ctx) => {
    if (!values.sending_application && !values.sending_facility) {
      ctx.addIssue({ code: "custom", path: ["sending_facility"], message: "Give the sending application or facility" });
    }
    const badPeer = lines(values.allowed_peers).find((item) => !NETWORK.test(item));
    if (badPeer) ctx.addIssue({ code: "custom", path: ["allowed_peers"], message: `${badPeer} is not an address or network` });
    const badType = lines(values.message_types).find((item) => !MESSAGE_TYPE.test(item.toUpperCase()));
    if (badType) ctx.addIssue({ code: "custom", path: ["message_types"], message: `${badType} is not ADT or ADT^A01` });
    if (values.usage === "forms") {
      ctx.addIssue({ code: "custom", path: ["usage"], message: "An HL7 v2 connection receives data" });
    }
  });

export type Hl7FormValues = z.input<typeof hl7FormSchema>;
export type Hl7FormOutput = z.output<typeof hl7FormSchema>;

export function hl7DefaultValues(): Hl7FormValues {
  return {
    name: "HL7 v2 connection",
    description: "",
    usage: "pull",
    search_index: false,
    active: true,
    sending_application: "",
    sending_facility: "",
    allowed_peers: "",
    message_types: "",
    store_raw: true,
  };
}

export function fromHl7Connection(connection: Hl7Connection): Hl7FormValues {
  const { spec } = connection;
  return {
    name: connection.name,
    description: connection.description ?? "",
    usage: connection.usage ?? "pull",
    search_index: connection.search_index ?? false,
    active: connection.status === "active",
    sending_application: spec.sending_application ?? "",
    sending_facility: spec.sending_facility ?? "",
    allowed_peers: spec.allowed_peers.join("\n"),
    message_types: spec.message_types.join("\n"),
    store_raw: spec.store_raw,
  };
}

export function toHl7Spec(values: Hl7FormOutput): Hl7Spec {
  return {
    sending_application: values.sending_application || null,
    sending_facility: values.sending_facility || null,
    allowed_peers: lines(values.allowed_peers),
    message_types: lines(values.message_types).map((item) => item.toUpperCase()),
    store_raw: values.store_raw,
  };
}

export function toHl7Create(values: Hl7FormOutput): ConnectionCreate {
  return {
    type: "hl7v2",
    name: values.name,
    description: values.description || null,
    spec: toHl7Spec(values),
    usage: values.usage,
    search_index: values.search_index,
    active: values.active,
  };
}

export function toHl7Update(values: Hl7FormOutput): ConnectionUpdate {
  const { active: _active, type: _type, ...create } = toHl7Create(values);
  return create;
}
