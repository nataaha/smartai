import { useFormRuntime } from "../context";
import { useDataSourceOptions, useLookup } from "../queries";
import type { DataSource, JsonSchema, Option, TableColumn, UIField } from "../types";

/**
 * A field's options: its own, its data source's (inline, named, fetched, or the
 * first `limit` of a connection's), or the schema's enum.
 */
export function useOptions(field: UIField | TableColumn, schema: JsonSchema): { options: Option[]; isLoading: boolean } {
  const { definition } = useFormRuntime();
  let source: DataSource | null | undefined = field.dataSource;
  if (source?.type === "ref") source = definition.lookups[source.ref ?? ""];
  const fromSource = useDataSourceOptions(field.options ? null : source);
  const connection = !field.options && source?.type === "connection" ? { ...source, minChars: 0 } : null;
  const fromConnection = useLookup(connection, { q: "" });
  if (field.options) return { options: field.options, isLoading: false };
  if (connection) return { options: fromConnection.data?.options ?? [], isLoading: fromConnection.isLoading };
  if (source) return fromSource;
  return { options: (schema.enum ?? []).map((value) => ({ value })), isLoading: false };
}
