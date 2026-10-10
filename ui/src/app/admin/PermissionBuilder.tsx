/**
 * Builds the two halves of a Casdoor permission:
 *
 *   resources  organisation:application:resource[:subresource]   (picked, not typed)
 *   actions    read, write, update, review, approve, …            (toggled)
 *
 * and previews the grants they make.
 */
import { useMemo, useState } from "react";
import { formatKey, grantsOf, isSegment, type ActionInfo, type AdminMe, type ResourceEntry } from "../../admin";
import { buttonClass, inputClass } from "../../forms/context";
import { Icon, ICON } from "../workspace/ui";
import { Chip } from "./parts";

export const KIND_LABELS: Record<ResourceEntry["kind"], string> = {
  system: "Platform",
  form: "Forms",
  integration: "Integrations",
  dashboard: "Dashboards",
  custom: "Custom",
};

const CUSTOM = "__custom__";
const WHOLE = "";

export function ResourcePicker({
  me,
  catalogue,
  onAdd,
}: {
  me: AdminMe;
  catalogue: ResourceEntry[];
  onAdd: (key: string) => void;
}) {
  const organization = me.organization ?? "*";
  const [choice, setChoice] = useState<string>("");
  const [sub, setSub] = useState<string>(WHOLE);
  const [customResource, setCustomResource] = useState("");
  const [customSub, setCustomSub] = useState("");

  const entry = catalogue.find((item) => item.key === choice);
  const grouped = useMemo(() => {
    const groups = new Map<string, ResourceEntry[]>();
    for (const item of catalogue) groups.set(item.kind, [...(groups.get(item.kind) ?? []), item]);
    return [...groups.entries()];
  }, [catalogue]);

  let key: string | null = null;
  if (choice === CUSTOM) {
    const resource = customResource.trim();
    const part = customSub.trim();
    if (resource && isSegment(resource) && (!part || isSegment(part))) {
      key = formatKey({ organization, application: me.application, resource, sub: part || undefined });
    }
  } else if (entry) {
    const part = sub === CUSTOM ? customSub.trim() : sub;
    if (!part || isSegment(part)) key = part && !entry.sub ? `${entry.key}:${part}` : entry.key;
  }

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/60 p-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1">
          <span className="block text-xs font-medium text-slate-600">Resource</span>
          <select
            aria-label="Resource"
            value={choice}
            onChange={(event) => {
              setChoice(event.target.value);
              setSub(WHOLE);
            }}
            className={inputClass}
          >
            <option value="">Choose a form, integration or platform area…</option>
            {grouped.map(([kind, items]) => (
              <optgroup key={kind} label={KIND_LABELS[kind as ResourceEntry["kind"]]}>
                {items.map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.display_name}
                  </option>
                ))}
              </optgroup>
            ))}
            <option value={CUSTOM}>Other (type a name)…</option>
          </select>
        </label>
        {choice === CUSTOM ? (
          <label className="space-y-1">
            <span className="block text-xs font-medium text-slate-600">Resource name</span>
            <input aria-label="Resource name" value={customResource} onChange={(event) => setCustomResource(event.target.value)} placeholder="e.g. malaria-dashboard" className={inputClass} />
          </label>
        ) : (
          entry &&
          !entry.sub && (
            <label className="space-y-1">
              <span className="block text-xs font-medium text-slate-600">Part (optional)</span>
              <select aria-label="Part" value={sub} onChange={(event) => setSub(event.target.value)} className={inputClass}>
                <option value={WHOLE}>All of it</option>
                {entry.subresources.map((part) => (
                  <option key={part.name} value={part.name}>
                    {part.display_name || part.name}
                  </option>
                ))}
                <option value={CUSTOM}>Another part (type a name)…</option>
              </select>
            </label>
          )
        )}
        {(choice === CUSTOM || sub === CUSTOM) && (
          <label className="space-y-1 sm:col-span-2">
            <span className="block text-xs font-medium text-slate-600">Part name {choice === CUSTOM && "(optional)"}</span>
            <input aria-label="Part name" value={customSub} onChange={(event) => setCustomSub(event.target.value)} placeholder="e.g. lab-result, pharmacy, diagnosis" className={inputClass} />
          </label>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <code className="truncate text-xs text-slate-500">{key ?? "organisation:application:resource[:part]"}</code>
        <button
          type="button"
          className={buttonClass}
          disabled={!key}
          onClick={() => {
            if (!key) return;
            onAdd(key);
            setChoice("");
            setSub(WHOLE);
            setCustomResource("");
            setCustomSub("");
          }}
        >
          <Icon d={ICON.plus} /> Add resource
        </button>
      </div>
    </div>
  );
}

export function ActionToggles({ actions, value, onChange }: { actions: ActionInfo[]; value: string[]; onChange: (value: string[]) => void }) {
  const [custom, setCustom] = useState("");
  const known = new Set(actions.map((action) => action.name));
  const extra = value.filter((action) => !known.has(action));
  const toggle = (name: string) => onChange(value.includes(name) ? value.filter((v) => v !== name) : [...value, name]);
  const all = value.includes("manage") || value.includes("*");
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {actions.map((action) => {
          const on = value.includes(action.name);
          const implied = all && !on && action.name !== "manage";
          return (
            <button
              key={action.name}
              type="button"
              aria-pressed={on}
              title={action.description}
              onClick={() => toggle(action.name)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-sm transition ${
                on
                  ? "border-indigo-600 bg-indigo-600 text-white"
                  : implied
                    ? "border-indigo-200 bg-indigo-50 text-indigo-500"
                    : "border-slate-300 bg-white text-slate-700 hover:border-indigo-300"
              }`}
            >
              {on && <Icon d={ICON.check} className="size-3.5" />}
              {action.label}
            </button>
          );
        })}
        {extra.map((action) => (
          <Chip key={action} tone="violet" onRemove={() => toggle(action)}>
            {action}
          </Chip>
        ))}
      </div>
      <div className="flex gap-2">
        <input
          aria-label="Custom action"
          value={custom}
          onChange={(event) => setCustom(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              const name = custom.trim().toLowerCase();
              if (isSegment(name) && !value.includes(name)) onChange([...value, name]);
              setCustom("");
            }
          }}
          placeholder="Another action, e.g. dispense — press Enter"
          className={`${inputClass} max-w-sm`}
        />
      </div>
      {all && <p className="text-xs text-indigo-600">Full control includes every action, also ones added later.</p>}
    </div>
  );
}

export function GrantPreview({ resources, actions }: { resources: string[]; actions: string[] }) {
  const grants = grantsOf(resources, actions);
  if (!grants.length) return <p className="text-xs text-slate-400">Pick at least one resource and one action.</p>;
  return (
    <div className="rounded-md bg-slate-900 px-3 py-2 font-mono text-xs leading-5 text-slate-100">
      {grants.slice(0, 8).map((grant) => (
        <div key={grant} className="truncate">
          {grant}
        </div>
      ))}
      {grants.length > 8 && <div className="text-slate-400">… and {grants.length - 8} more</div>}
    </div>
  );
}

/** Resource list (removable) + picker + action toggles + preview. */
export function PermissionBuilder({
  me,
  catalogue,
  resources,
  actions,
  onResources,
  onActions,
}: {
  me: AdminMe;
  catalogue: ResourceEntry[];
  resources: string[];
  actions: string[];
  onResources: (value: string[]) => void;
  onActions: (value: string[]) => void;
}) {
  const names = new Map(catalogue.map((entry) => [entry.key, entry.display_name]));
  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <p className="text-sm font-medium text-slate-800">On</p>
        {resources.length > 0 && (
          <ul className="space-y-1">
            {resources.map((key) => (
              <li key={key} className="flex items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3 py-1.5">
                <span className="min-w-0">
                  {names.get(key) && <span className="block text-sm text-slate-800">{names.get(key)}</span>}
                  <code className="block truncate text-xs text-slate-500">{key}</code>
                </span>
                <button type="button" aria-label={`Remove ${key}`} onClick={() => onResources(resources.filter((r) => r !== key))} className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700">
                  <Icon d={ICON.close} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <ResourcePicker me={me} catalogue={catalogue} onAdd={(key) => !resources.includes(key) && onResources([...resources, key])} />
      </div>
      <div className="space-y-2">
        <p className="text-sm font-medium text-slate-800">Can</p>
        <ActionToggles actions={me.actions} value={actions} onChange={onActions} />
      </div>
      <GrantPreview resources={resources} actions={actions} />
    </div>
  );
}
