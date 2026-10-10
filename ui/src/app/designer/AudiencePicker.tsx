/**
 * "Who may …": Casdoor roles, groups and people, chosen from the organisation's
 * directory (`GET /auth/directory`). The names are only references — membership
 * is managed in Casdoor and checked by the server on every request.
 */
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { getDirectory, type Directory } from "../../auth/api";
import type { Audience } from "./model";

export function useDirectory() {
  return useQuery({ queryKey: ["auth", "directory"], queryFn: getDirectory, staleTime: 5 * 60 * 1000, retry: false });
}

type Kind = "roles" | "groups" | "users";

const KIND_STYLE: Record<Kind, string> = {
  roles: "bg-indigo-50 text-indigo-700 ring-indigo-600/20",
  groups: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
  users: "bg-slate-100 text-slate-700 ring-slate-500/20",
};
const KIND_LABEL: Record<Kind, string> = { roles: "Role", groups: "Group", users: "Person" };

function suggestions(directory: Directory | undefined, kind: Kind): { name: string; label: string }[] {
  if (!directory) return [];
  if (kind === "roles") {
    const names = new Map<string, string>();
    for (const role of directory.roles) names.set(role.name, role.displayName || role.name);
    for (const role of directory.appRoles) if (!names.has(role)) names.set(role, role);
    return [...names].map(([name, label]) => ({ name, label }));
  }
  if (kind === "groups") return directory.groups.map((group) => ({ name: group.name, label: group.displayName || group.name }));
  return [];
}

export function AudiencePicker({
  value,
  onChange,
  allowOwner = false,
  emptyLabel,
}: {
  value: Audience;
  onChange: (value: Audience) => void;
  allowOwner?: boolean;
  /** What an empty selection means here, e.g. "Everyone in the organisation". */
  emptyLabel: string;
}) {
  const directory = useDirectory();
  const [kind, setKind] = useState<Kind>("roles");
  const [text, setText] = useState("");
  const listId = useId();
  const options = suggestions(directory.data, kind).filter((option) => !value[kind].includes(option.name));

  const add = (name: string) => {
    const clean = name.trim();
    if (!clean || value[kind].includes(clean)) return;
    onChange({ ...value, [kind]: [...value[kind], clean] });
    setText("");
  };
  const remove = (which: Kind, name: string) => onChange({ ...value, [which]: value[which].filter((item) => item !== name) });
  const chips = (["roles", "groups", "users"] as Kind[]).flatMap((which) => value[which].map((name) => ({ which, name })));
  const empty = !chips.length && !value.owner;

  return (
    <div className="space-y-2">
      <div className="flex min-h-9 flex-wrap items-center gap-1.5">
        {empty && <span className="text-sm text-slate-500 italic">{emptyLabel}</span>}
        {value.owner && (
          <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800 ring-1 ring-amber-600/20 ring-inset">
            The person who started it
            <button type="button" aria-label="Remove: the person who started it" className="hover:text-amber-950" onClick={() => onChange({ ...value, owner: false })}>
              ×
            </button>
          </span>
        )}
        {chips.map(({ which, name }) => (
          <span key={`${which}:${name}`} className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${KIND_STYLE[which]}`}>
            <span className="opacity-60">{KIND_LABEL[which]}</span> {name}
            <button type="button" aria-label={`Remove ${KIND_LABEL[which].toLowerCase()} ${name}`} className="opacity-60 hover:opacity-100" onClick={() => remove(which, name)}>
              ×
            </button>
          </span>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Kind" className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm" value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          <option value="roles">Role</option>
          <option value="groups">Group</option>
          <option value="users">Person (user id)</option>
        </select>
        <input
          list={listId}
          aria-label={`Add a ${KIND_LABEL[kind].toLowerCase()}`}
          placeholder={kind === "users" ? "Casdoor user id" : `Pick or type a ${KIND_LABEL[kind].toLowerCase()}`}
          className="min-w-40 flex-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200 focus:outline-none"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              add(text);
            }
          }}
        />
        <datalist id={listId}>
          {options.map((option) => (
            <option key={option.name} value={option.name}>
              {option.label}
            </option>
          ))}
        </datalist>
        <button type="button" className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50" onClick={() => add(text)}>
          Add
        </button>
        {allowOwner && !value.owner && (
          <button type="button" className="text-sm font-medium text-indigo-600 hover:text-indigo-500" onClick={() => onChange({ ...value, owner: true })}>
            + The person who started it
          </button>
        )}
      </div>
      {options.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {options.slice(0, 12).map((option) => (
            <button
              key={option.name}
              type="button"
              onClick={() => add(option.name)}
              className="rounded-full border border-dashed border-slate-300 px-2 py-0.5 text-xs text-slate-600 hover:border-indigo-400 hover:text-indigo-700"
              title={option.name}
            >
              + {option.label}
            </button>
          ))}
        </div>
      )}
      {directory.data && !directory.data.available && (
        <p className="text-xs text-amber-700">Casdoor could not be reached: type role and group names as they are defined there.</p>
      )}
    </div>
  );
}
