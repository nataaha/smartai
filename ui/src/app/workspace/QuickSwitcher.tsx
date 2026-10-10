/** Ctrl/⌘ K: jump to any form, page or administration section by typing a few letters. */
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Icon, ICON } from "./ui";

export type SwitchItem = { id: string; label: string; href: string; group: string; hint?: string; icon?: string };

/** Letters of `needle` in order in `text` ("lbreq" matches "Lab request"); lower is better, -1 no match. */
export function fuzzyScore(text: string, needle: string): number {
  const haystack = text.toLowerCase();
  const query = needle.toLowerCase().replace(/\s+/g, "");
  if (!query) return 0;
  const direct = haystack.indexOf(query);
  if (direct >= 0) return direct;
  let position = -1;
  let gaps = 0;
  for (const ch of query) {
    const next = haystack.indexOf(ch, position + 1);
    if (next < 0) return -1;
    gaps += next - position - 1;
    position = next;
  }
  return 100 + gaps;
}

export function useQuickSwitcherHotkey(open: () => void) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        open();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
}

export function QuickSwitcher({ items, onClose }: { items: SwitchItem[]; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => input.current?.focus(), []);

  const results = useMemo(() => {
    if (!query.trim()) return items.slice(0, 30);
    return items
      .map((item) => ({ item, score: Math.min(...[item.label, `${item.group} ${item.label}`, item.hint ?? ""].map((text) => fuzzyScore(text, query)).map((s) => (s < 0 ? Infinity : s))) }))
      .filter(({ score }) => score !== Infinity)
      .sort((a, b) => a.score - b.score)
      .slice(0, 30)
      .map(({ item }) => item);
  }, [items, query]);

  const go = (item?: SwitchItem) => {
    if (!item) return;
    window.location.hash = item.href;
    onClose();
  };

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-slate-900/40 p-4 pt-[12vh]" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Go to" className="w-full max-w-lg overflow-hidden rounded-xl bg-white shadow-2xl" onMouseDown={(event) => event.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-slate-200 px-4">
          <Icon d={ICON.search} className="size-4 text-slate-400" />
          <input
            ref={input}
            aria-label="Go to"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setIndex(0);
            }}
            onKeyDown={(event) => {
              if (event.key === "ArrowDown") {
                event.preventDefault();
                setIndex((i) => Math.min(i + 1, results.length - 1));
              } else if (event.key === "ArrowUp") {
                event.preventDefault();
                setIndex((i) => Math.max(i - 1, 0));
              } else if (event.key === "Enter") {
                event.preventDefault();
                go(results[index]);
              } else if (event.key === "Escape") {
                onClose();
              }
            }}
            placeholder="Go to a form, page or setting…"
            className="flex-1 border-0 bg-transparent py-3.5 text-sm outline-none placeholder:text-slate-400"
          />
          <kbd className="rounded border border-slate-200 px-1.5 text-[10px] text-slate-400">Esc</kbd>
        </div>
        <ul role="listbox" className="max-h-[50vh] overflow-y-auto py-1">
          {results.length === 0 && <li className="px-4 py-6 text-center text-sm text-slate-500">Nothing matches “{query}”.</li>}
          {results.map((item, i) => (
            <li key={item.id} role="option" aria-selected={i === index}>
              <a
                href={item.href}
                onClick={onClose}
                onMouseEnter={() => setIndex(i)}
                className={`flex items-center gap-3 px-4 py-2 text-sm ${i === index ? "bg-indigo-50 text-indigo-800" : "text-slate-700"}`}
              >
                <Icon d={item.icon ?? ICON.forms} className="size-4 shrink-0 text-slate-400" />
                <span className="min-w-0 flex-1 truncate">{item.label}</span>
                <span className="shrink-0 text-xs text-slate-400">{item.hint ?? item.group}</span>
              </a>
            </li>
          ))}
        </ul>
      </div>
    </div>,
    document.body,
  );
}
