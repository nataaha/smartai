import { humanize, optionLabel, schemaAt } from "../context";
import { deepEqual, isDict, isEmpty } from "../expressions";
import type { FieldComponentProps } from "../context";
import type { JsonSchema, TableColumn, UIField } from "../types";
import { fileRefs, ImageGallery } from "./ImageUpload";
import { ReferenceLabel } from "./ReferenceField";
import { LookupLabel } from "./SearchField";
import { useOptions } from "./useOptions";

const EMPTY = <span className="text-slate-400">—</span>;

function Choice({ field, schema, value }: { field: UIField | TableColumn; schema: JsonSchema; value: unknown }) {
  const { options } = useOptions(field, schema);
  const match = options.find((option) => deepEqual(option.value, value));
  return <>{match ? optionLabel(match) : String(value)}</>;
}

/** The labels of the chosen options of a `multiselect`, one per line. */
function Choices({ field, schema, value }: { field: UIField | TableColumn; schema: JsonSchema; value: unknown[] }) {
  const { options } = useOptions(field, schema.items ?? {});
  const label = (item: unknown) => {
    const match = options.find((option) => deepEqual(option.value, item));
    return match ? optionLabel(match) : String(item);
  };
  return (
    <ul className="list-disc space-y-0.5 pl-4">
      {value.map((item, index) => (
        <li key={index}>{label(item)}</li>
      ))}
    </ul>
  );
}

function Rows({ field, schema, rows }: { field: UIField; schema: JsonSchema; rows: unknown[] }) {
  const items = schema.items ?? field.array?.itemSchema ?? {};
  const columns: TableColumn[] = field.columns ?? Object.keys(items.properties ?? {}).map((name) => ({ name }));
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
            {columns.map((column) => (
              <th key={column.name} className="px-2 py-1 font-medium">
                {column.label || schemaAt(items, column.name).title || humanize(column.name)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index} className="border-b border-slate-100">
              {columns.map((column) => (
                <td key={column.name} className="px-2 py-1">
                  <DisplayValue field={column} schema={schemaAt(items, column.name)} value={isDict(row) ? row[column.name] : undefined} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A field's value as read-only content — used in view mode and on the review step. */
export function DisplayValue({ field, schema, value }: { field: UIField | TableColumn; schema: JsonSchema; value: unknown }) {
  const component = field.component ?? "text";
  if (component === "image" || component === "file") {
    const files = fileRefs(value);
    return files.length ? <ImageGallery files={files} /> : EMPTY;
  }
  if (isEmpty(value)) return EMPTY;
  if (component === "table" && Array.isArray(value)) return <Rows field={field as UIField} schema={schema} rows={value} />;
  if (typeof value === "boolean") return <>{value ? "Yes" : "No"}</>;
  if (component === "multiselect" && Array.isArray(value)) return <Choices field={field} schema={schema} value={value} />;
  if (component === "select" || component === "radio") return <Choice field={field} schema={schema} value={value} />;
  if (component === "reference") return <ReferenceLabel field={field} value={value} />;
  if (field.dataSource?.type === "connection") return <LookupLabel field={field} value={value} />;
  if (component === "search") return <Choice field={field} schema={schema} value={value} />;
  if (typeof value === "object") return <code className="text-xs">{JSON.stringify(value)}</code>;
  return <span className="whitespace-pre-wrap">{String(value)}</span>;
}

export type { FieldComponentProps };
