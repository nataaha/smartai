/** Building blocks of the Administration pages: drawer, pickers, toggles, chips. */
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { buttonClass, inputClass } from "../../forms/context";
import { Icon, ICON } from "../workspace/ui";

/** A panel that slides in from the right, over the list it was opened from. */
export function Drawer({
  title,
  subtitle,
  onClose,
  children,
  footer,
  wide = false,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  const headingId = useId();
  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [onClose]);
  return createPortal(
    <div className="fixed inset-0 z-40 flex justify-end">
      <button type="button" aria-label="Close panel" className="absolute inset-0 bg-slate-900/30 backdrop-blur-[1px]" onClick={onClose} />
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
        className={`relative flex h-full w-full flex-col bg-white shadow-2xl ${wide ? "max-w-3xl" : "max-w-xl"}`}
      >
        <header className="flex items-start justify-between gap-3 border-b border-slate-200 px-5 py-4 sm:px-6">
          <div className="min-w-0">
            <h2 id={headingId} className="truncate text-lg font-semibold text-slate-900">
              {title}
            </h2>
            {subtitle && <div className="mt-0.5 text-sm text-slate-500">{subtitle}</div>}
          </div>
          <button type="button" aria-label="Close" className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700" onClick={onClose}>
            <Icon d={ICON.close} className="size-5" />
          </button>
        </header>
        <div className="flex-1 overflow-y-auto px-5 py-5 sm:px-6">{children}</div>
        {footer && <footer className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-200 bg-slate-50 px-5 py-3 sm:px-6">{footer}</footer>}
      </section>
    </div>,
    document.body,
  );
}

export function Field({ label, hint, children, htmlFor }: { label: string; hint?: ReactNode; children: ReactNode; htmlFor?: string }) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={htmlFor} className="block text-sm font-medium text-slate-800">
        {label}
      </label>
      {children}
      {hint && <p className="text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

export function Section({ title, description, children, action }: { title: string; description?: ReactNode; children: ReactNode; action?: ReactNode }) {
  return (
    <section className="space-y-3 border-t border-slate-100 pt-5 first:border-t-0 first:pt-0">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
          {description && <p className="mt-0.5 text-xs text-slate-500">{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

const TONES = {
  slate: "bg-slate-100 text-slate-700 ring-slate-500/10",
  indigo: "bg-indigo-50 text-indigo-700 ring-indigo-600/15",
  emerald: "bg-emerald-50 text-emerald-700 ring-emerald-600/15",
  amber: "bg-amber-50 text-amber-800 ring-amber-600/20",
  red: "bg-red-50 text-red-700 ring-red-600/15",
  violet: "bg-violet-50 text-violet-700 ring-violet-600/15",
};
export type Tone = keyof typeof TONES;

export function Chip({ children, tone = "slate", title, onRemove }: { children: ReactNode; tone?: Tone; title?: string; onRemove?: () => void }) {
  return (
    <span title={title} className={`inline-flex max-w-full items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[tone]}`}>
      <span className="truncate">{children}</span>
      {onRemove && (
        <button type="button" onClick={onRemove} className="-mr-0.5 rounded-full p-0.5 opacity-60 hover:bg-black/5 hover:opacity-100" aria-label={`Remove ${typeof children === "string" ? children : ""}`}>
          <Icon d={ICON.close} className="size-3" />
        </button>
      )}
    </span>
  );
}

/** Up to `max` chips, then "+n". */
export function ChipList({ items, tone, max = 3, empty = "—" }: { items: string[]; tone?: Tone; max?: number; empty?: string }) {
  if (!items.length) return <span className="text-xs text-slate-400">{empty}</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {items.slice(0, max).map((item) => (
        <Chip key={item} tone={tone}>
          {item}
        </Chip>
      ))}
      {items.length > max && (
        <span className="text-xs text-slate-500" title={items.slice(max).join(", ")}>
          +{items.length - max}
        </span>
      )}
    </span>
  );
}

const AVATAR_TONES = ["from-indigo-500 to-sky-400", "from-emerald-500 to-teal-400", "from-amber-500 to-orange-400", "from-fuchsia-500 to-pink-400", "from-violet-500 to-indigo-400"];

export function Avatar({ name, size = "size-9" }: { name: string; size?: string }) {
  const initials = name
    .split(/[\s._@-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join("");
  const tone = AVATAR_TONES[[...name].reduce((sum, ch) => sum + ch.charCodeAt(0), 0) % AVATAR_TONES.length];
  return (
    <span className={`grid ${size} shrink-0 place-items-center rounded-full bg-gradient-to-br ${tone} text-xs font-semibold text-white uppercase`} aria-hidden="true">
      {initials || "?"}
    </span>
  );
}

export function Toggle({ checked, onChange, label, description }: { checked: boolean; onChange: (value: boolean) => void; label: string; description?: string }) {
  return (
    <label className="flex cursor-pointer items-start justify-between gap-4">
      <span>
        <span className="block text-sm font-medium text-slate-800">{label}</span>
        {description && <span className="block text-xs text-slate-500">{description}</span>}
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={() => onChange(!checked)}
        className={`relative mt-0.5 inline-flex h-5 w-9 shrink-0 rounded-full transition ${checked ? "bg-indigo-600" : "bg-slate-300"}`}
      >
        <span className={`absolute top-0.5 size-4 rounded-full bg-white shadow transition ${checked ? "left-4.5" : "left-0.5"}`} />
      </button>
    </label>
  );
}

export type PickerOption = { value: string; label?: string; hint?: string };

/**
 * Pick several of many: the chosen ones as chips, a search box that filters the
 * rest. Enter takes the first match; Backspace in an empty box drops the last chip.
 */
export function MultiPicker({
  label,
  options,
  value,
  onChange,
  placeholder = "Search…",
  tone = "indigo",
  allowCustom = false,
  disabled = false,
}: {
  label: string;
  options: PickerOption[];
  value: string[];
  onChange: (value: string[]) => void;
  placeholder?: string;
  tone?: Tone;
  allowCustom?: boolean;
  disabled?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const listId = useId();
  const byValue = useMemo(() => new Map(options.map((option) => [option.value, option])), [options]);
  const matches = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return options
      .filter((option) => !value.includes(option.value))
      .filter((option) => !needle || [option.value, option.label ?? "", option.hint ?? ""].some((text) => text.toLowerCase().includes(needle)))
      .slice(0, 50);
  }, [options, value, query]);

  useEffect(() => {
    const close = (event: MouseEvent) => box.current && !box.current.contains(event.target as Node) && setOpen(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  const add = (item: string) => {
    if (item && !value.includes(item)) onChange([...value, item]);
    setQuery("");
  };
  const custom = allowCustom && query.trim() && !byValue.has(query.trim()) ? query.trim() : null;

  return (
    <div ref={box} className="relative">
      <div
        className={`flex min-h-10 flex-wrap items-center gap-1.5 rounded-md border border-slate-300 bg-white px-2 py-1.5 shadow-xs focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-200 ${disabled ? "bg-slate-100" : ""}`}
      >
        {value.map((item) => (
          <Chip key={item} tone={tone} title={byValue.get(item)?.hint} onRemove={disabled ? undefined : () => onChange(value.filter((v) => v !== item))}>
            {byValue.get(item)?.label || item}
          </Chip>
        ))}
        <input
          aria-label={label}
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          disabled={disabled}
          value={query}
          placeholder={value.length ? "" : placeholder}
          onFocus={() => setOpen(true)}
          onChange={(event) => {
            setQuery(event.target.value);
            setOpen(true);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              if (matches[0]) add(matches[0].value);
              else if (custom) add(custom);
            } else if (event.key === "Backspace" && !query && value.length) {
              onChange(value.slice(0, -1));
            } else if (event.key === "Escape") {
              setOpen(false);
            }
          }}
          className="min-w-24 flex-1 border-0 bg-transparent px-1 py-0.5 text-sm outline-none placeholder:text-slate-400"
        />
      </div>
      {open && !disabled && (matches.length > 0 || custom) && (
        <ul id={listId} role="listbox" className="absolute z-20 mt-1 max-h-64 w-full overflow-y-auto rounded-md border border-slate-200 bg-white py-1 text-sm shadow-lg">
          {matches.map((option) => (
            <li key={option.value} role="option" aria-selected="false">
              <button
                type="button"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => add(option.value)}
                className="flex w-full items-baseline justify-between gap-3 px-3 py-1.5 text-left hover:bg-indigo-50"
              >
                <span className="truncate text-slate-800">{option.label || option.value}</span>
                <span className="shrink-0 truncate text-xs text-slate-400">{option.hint ?? (option.label ? option.value : "")}</span>
              </button>
            </li>
          ))}
          {custom && (
            <li role="option" aria-selected="false">
              <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => add(custom)} className="w-full px-3 py-1.5 text-left text-indigo-700 hover:bg-indigo-50">
                Add “{custom}”
              </button>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

/** "1 member", "3 members". */
export const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;

export function SearchBox({ value, onChange, placeholder }: { value: string; onChange: (value: string) => void; placeholder: string }) {
  return (
    <label className="relative block min-w-48 flex-1 sm:max-w-xs">
      <span className="sr-only">{placeholder}</span>
      <Icon d={ICON.search} className="pointer-events-none absolute top-2.5 left-3 size-4 text-slate-400" />
      <input type="search" value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} className={`${inputClass} pl-9`} />
    </label>
  );
}

/** Delete, after a second click. */
export function DeleteButton({ label, onConfirm, pending, disabled }: { label: string; onConfirm: () => void; pending?: boolean; disabled?: boolean }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const timer = window.setTimeout(() => setArmed(false), 4000);
    return () => window.clearTimeout(timer);
  }, [armed]);
  return (
    <button
      type="button"
      disabled={pending || disabled}
      onClick={() => (armed ? onConfirm() : setArmed(true))}
      className={`${buttonClass.replace("text-slate-700", "")} mr-auto ${armed ? "border-red-300 bg-red-50 text-red-700 hover:bg-red-100" : "text-red-600"}`}
    >
      <Icon d={ICON.trash} />
      {pending ? "Deleting…" : armed ? `Click again to delete` : label}
    </button>
  );
}

/** Segmented choice, e.g. Allow / Deny. */
export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string }[]; onChange: (value: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-lg bg-slate-100 p-0.5">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          role="radio"
          aria-checked={value === option.value}
          onClick={() => onChange(option.value)}
          className={`rounded-md px-3 py-1 text-sm font-medium transition ${value === option.value ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-800"}`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
