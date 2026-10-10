/** Small presentational pieces shared by the workspace pages. */
import type { ReactNode } from "react";

/** Workflow states get a colour by what they usually mean; unknown states stay neutral. */
const STATE_TONES: [RegExp, string][] = [
  [/approv|accept|complete|done|closed|verified|published|succeed|active/, "bg-emerald-50 text-emerald-700 ring-emerald-600/20"],
  [/reject|declin|cancel|archiv|fail/, "bg-red-50 text-red-700 ring-red-600/20"],
  [/review|pending|submitted|waiting|assess|running/, "bg-amber-50 text-amber-800 ring-amber-600/20"],
  [/draft|new|open|reopen|stop|paus/, "bg-slate-100 text-slate-700 ring-slate-500/20"],
];

export function StateBadge({ state }: { state: string }) {
  const tone = STATE_TONES.find(([pattern]) => pattern.test(state.toLowerCase()))?.[1] ?? "bg-indigo-50 text-indigo-700 ring-indigo-600/20";
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium capitalize ring-1 ring-inset ${tone}`}>
      {state.replace(/[-_]/g, " ")}
    </span>
  );
}

export function CountBadge({ count, tone = "indigo" }: { count?: number; tone?: "indigo" | "slate" }) {
  if (!count) return null;
  const colours = tone === "indigo" ? "bg-indigo-600 text-white" : "bg-slate-200 text-slate-700";
  return (
    <span className={`ml-auto inline-flex min-w-5 items-center justify-center rounded-full px-1.5 text-[11px] leading-5 font-semibold ${colours}`}>
      {count > 99 ? "99+" : count}
    </span>
  );
}

export function PageHeader({ title, description, actions, eyebrow }: { title: string; description?: ReactNode; actions?: ReactNode; eyebrow?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow && <div className="mb-1 text-xs font-medium text-slate-500">{eyebrow}</div>}
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
        {description && <p className="mt-1 max-w-2xl text-sm text-slate-600">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-xl border border-slate-200 bg-white shadow-xs ${className}`}>{children}</div>;
}

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed border-slate-300 bg-white px-6 py-10 text-center">
      <p className="text-sm font-semibold text-slate-900">{title}</p>
      {children && <p className="mx-auto mt-1 max-w-md text-sm text-slate-600">{children}</p>}
      {action && <div className="mt-4 flex justify-center">{action}</div>}
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
      {error instanceof Error ? error.message : String(error)}
    </p>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <p className="text-sm text-slate-500" role="status">
      {label}
    </p>
  );
}

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31_536_000],
  ["month", 2_592_000],
  ["week", 604_800],
  ["day", 86_400],
  ["hour", 3_600],
  ["minute", 60],
];

/** "3 hours ago", with the exact time on hover. */
export function TimeAgo({ value }: { value: string }) {
  const date = new Date(value);
  const seconds = (date.getTime() - Date.now()) / 1000;
  const [unit, size] = UNITS.find(([, size]) => Math.abs(seconds) >= size) ?? ["second", 1];
  return (
    <time dateTime={value} title={date.toLocaleString()}>
      {relative.format(Math.round(seconds / size), unit)}
    </time>
  );
}

/** A short label for an instance: its first text-like value, else its id. */
export function instanceTitle(data: Record<string, unknown>, id: string): string {
  const preferred = ["title", "name", "fullName", "siteName", "facilityName"];
  for (const key of preferred) {
    if (typeof data[key] === "string" && data[key]) return data[key] as string;
  }
  const first = Object.values(data).find((value) => typeof value === "string" && value.length > 1 && value.length < 80);
  return typeof first === "string" ? first : `#${id.slice(0, 8)}`;
}

export function Icon({ d, className = "size-4" }: { d: string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={d} />
    </svg>
  );
}

export const ICON = {
  home: "M3 11.5 12 4l9 7.5M5 10v10h5v-6h4v6h5V10",
  inbox: "M3 13h5l1.5 3h5L16 13h5M5 5h14l2 8v6H3v-6l2-8Z",
  sent: "M4 12h11m0 0-4-4m4 4-4 4M20 5v14",
  forms: "M8 4h8l3 3v13H5V4h3Zm0 6h8m-8 4h8m-8 4h5",
  design: "M4 20h4L19 9l-4-4L4 16v4Zm9-13 4 4",
  plus: "M12 5v14M5 12h14",
  search: "m20 20-4-4m1-5a6 6 0 1 1-12 0 6 6 0 0 1 12 0Z",
  menu: "M4 7h16M4 12h16M4 17h16",
  close: "M6 6l12 12M18 6 6 18",
  chevron: "m9 6 6 6-6 6",
  building: "M4 20V6l8-3 8 3v14M9 20v-4h6v4M8 9h.01M12 9h.01M16 9h.01M8 13h.01M12 13h.01M16 13h.01",
  logout: "M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3",
  connection: "M9 15l6-6M10 6l1.5-1.5a4.24 4.24 0 0 1 6 6L16 12M14 18l-1.5 1.5a4.24 4.24 0 0 1-6-6L8 12",
  users: "M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1M9 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm13 9v-1a4 4 0 0 0-3-3.87M16 4.13a3 3 0 0 1 0 5.74",
  shield: "M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6l-8-3Zm-3 9 2 2 4-4",
  key: "M15 7a4 4 0 1 1-3.87 5H9v2H7v2H4v-3l5.13-5.13A4 4 0 0 1 15 7Zm1 0h.01",
  group: "M4 7h16M4 12h10M4 17h7m6-3 4 4m0-4-4 4",
  cube: "M12 3 4 7.5v9L12 21l8-4.5v-9L12 3Zm0 0v9m0 0 8-4.5M12 12 4 7.5",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm7.4-1.5 1.6 1-2 3.4-1.8-.7a7 7 0 0 1-2.2 1.3L14.7 21h-4l-.3-2.5a7 7 0 0 1-2.2-1.3l-1.8.7-2-3.4 1.6-1a7 7 0 0 1 0-2.6l-1.6-1 2-3.4 1.8.7a7 7 0 0 1 2.2-1.3L10.7 3h4l.3 2.5a7 7 0 0 1 2.2 1.3l1.8-.7 2 3.4-1.6 1a7 7 0 0 1 0 2.6Z",
  check: "m5 12 5 5 9-10",
  trash: "M4 7h16M10 11v6m4-6v6M6 7l1 13h10l1-13M9 7V4h6v3",
  chevronDown: "m6 9 6 6 6-6",
  command: "M9 6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3V6Z",
  sparkle: "M12 3v4m0 10v4M3 12h4m10 0h4M6 6l2.5 2.5m7 7L18 18M6 18l2.5-2.5m7-7L18 6",
  chart: "M4 20V10m6 10V4m6 16v-7m4 7H2",
};
