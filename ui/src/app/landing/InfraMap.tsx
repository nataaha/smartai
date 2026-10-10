/** Stylised infrastructure map for the landing page: terrain, networks, sites and coverage. */

type Site = { x: number; y: number; kind: "health" | "water" | "power" | "school"; label?: string };

const SITES: Site[] = [
  { x: 168, y: 142, kind: "health", label: "District hospital" },
  { x: 402, y: 96, kind: "power", label: "Substation N-4" },
  { x: 560, y: 210, kind: "water", label: "Borehole cluster" },
  { x: 300, y: 300, kind: "school" },
  { x: 470, y: 372, kind: "health", label: "HC III Kibuye" },
  { x: 656, y: 118, kind: "school" },
  { x: 120, y: 360, kind: "water" },
  { x: 690, y: 330, kind: "power" },
  { x: 250, y: 450, kind: "school" },
];

const COLOR: Record<Site["kind"], string> = {
  health: "#f472b6",
  water: "#38bdf8",
  power: "#facc15",
  school: "#a78bfa",
};

const CONTOURS = [
  "M40 220 C120 160 220 190 280 150 S420 70 520 120 S700 150 780 90",
  "M20 270 C130 210 230 240 300 200 S430 120 540 170 S710 200 800 140",
  "M0 330 C140 270 240 300 320 260 S450 180 560 230 S720 260 800 210",
  "M560 470 C600 420 680 410 720 440 S790 500 760 520",
  "M590 500 C620 460 680 452 708 474",
];

export function InfraMap({ className = "", cover = false }: { className?: string; cover?: boolean }) {
  return (
    <svg viewBox="0 0 800 520" preserveAspectRatio={cover ? "xMidYMid slice" : undefined} className={className} role="img" aria-label="Map of sites, roads, power lines and service coverage">
      <defs>
        <pattern id="im-grid" width="40" height="40" patternUnits="userSpaceOnUse">
          <path d="M40 0H0V40" fill="none" stroke="#1e293b" strokeWidth="1" />
        </pattern>
        <radialGradient id="im-glow" cx="50%" cy="45%" r="65%">
          <stop offset="0%" stopColor="#1e1b4b" />
          <stop offset="100%" stopColor="#020617" />
        </radialGradient>
        <radialGradient id="im-zone">
          <stop offset="0%" stopColor="#6366f1" stopOpacity="0.32" />
          <stop offset="100%" stopColor="#6366f1" stopOpacity="0" />
        </radialGradient>
      </defs>

      <rect width="800" height="520" fill="url(#im-glow)" />
      <rect width="800" height="520" fill="url(#im-grid)" opacity="0.6" />

      {/* Terrain */}
      <g fill="none" stroke="#334155" strokeWidth="1.2" opacity="0.8">
        {CONTOURS.map((d) => (
          <path key={d} d={d} />
        ))}
      </g>

      {/* River and lake */}
      <path d="M-10 410 C90 400 150 440 230 420 S360 330 430 300 S560 300 620 260 S720 190 810 200" fill="none" stroke="#0ea5e9" strokeOpacity="0.35" strokeWidth="9" strokeLinecap="round" />
      <ellipse cx="96" cy="210" rx="52" ry="30" fill="#0ea5e9" fillOpacity="0.18" stroke="#38bdf8" strokeOpacity="0.4" />

      {/* Service coverage */}
      <circle cx="168" cy="142" r="96" fill="url(#im-zone)" />
      <circle cx="470" cy="372" r="110" fill="url(#im-zone)" />
      <circle cx="470" cy="372" r="110" fill="none" stroke="#818cf8" strokeOpacity="0.5" strokeDasharray="4 6" />
      <circle cx="168" cy="142" r="96" fill="none" stroke="#818cf8" strokeOpacity="0.5" strokeDasharray="4 6" />

      {/* Planned extension, drawn in */}
      <path className="im-draw" d="M560 210 C600 260 640 300 690 330" fill="none" stroke="#34d399" strokeWidth="2.5" strokeDasharray="8 7" />

      {/* Roads */}
      <g fill="none" stroke="#f59e0b" strokeLinecap="round" strokeLinejoin="round">
        <path d="M0 160 L168 142 L300 300 L470 372 L800 400" strokeWidth="3.5" strokeOpacity="0.85" />
        <path d="M168 142 L402 96 L656 118 L800 80" strokeWidth="2.5" strokeOpacity="0.7" />
        <path d="M300 300 L250 450 L230 520" strokeWidth="2" strokeOpacity="0.6" />
        <path d="M402 96 L560 210 L470 372" strokeWidth="2" strokeOpacity="0.6" />
        <path d="M120 360 L300 300" strokeWidth="1.6" strokeOpacity="0.5" />
      </g>

      {/* Power lines */}
      <g fill="none" stroke="#facc15" strokeOpacity="0.55" strokeWidth="1.4" strokeDasharray="2 6">
        <path d="M402 96 L690 330" />
        <path d="M402 96 L168 142" />
        <path d="M690 330 L470 372" />
      </g>

      {/* Sites */}
      {SITES.map((site, index) => (
        <g key={`${site.x}-${site.y}`} transform={`translate(${site.x} ${site.y})`}>
          <circle className="im-pulse" r="7" fill="none" stroke={COLOR[site.kind]} strokeWidth="2" style={{ animationDelay: `${index * 0.45}s` }} />
          <circle r="6" fill="#020617" stroke={COLOR[site.kind]} strokeWidth="2.5" />
          <circle r="2.4" fill={COLOR[site.kind]} />
          {site.label && (
            <g transform="translate(12 -12)">
              <rect x="0" y="-11" width={site.label.length * 6.1 + 14} height="20" rx="5" fill="#0f172a" fillOpacity="0.85" stroke="#334155" />
              <text x="7" y="3" fontSize="10.5" fill="#cbd5e1" fontFamily="ui-sans-serif, system-ui, sans-serif">
                {site.label}
              </text>
            </g>
          )}
        </g>
      ))}

      {/* Scale and north */}
      <g transform="translate(24 492)" fontFamily="ui-sans-serif, system-ui, sans-serif" fontSize="10" fill="#94a3b8">
        <path d="M0 0H100" stroke="#94a3b8" strokeWidth="2" />
        <path d="M0 -4V4M50 -3V3M100 -4V4" stroke="#94a3b8" strokeWidth="1.5" />
        <text x="0" y="-8">0</text>
        <text x="92" y="-8">5 km</text>
      </g>
      <g transform="translate(766 36)" fontFamily="ui-sans-serif, system-ui, sans-serif" fontSize="11" fill="#94a3b8" textAnchor="middle">
        <path d="M0 -14 L7 6 L0 2 L-7 6 Z" fill="#94a3b8" />
        <text y="20">N</text>
      </g>
    </svg>
  );
}

export const SITE_LEGEND = [
  { label: "Health facilities", color: COLOR.health },
  { label: "Water points", color: COLOR.water },
  { label: "Power", color: COLOR.power },
  { label: "Schools", color: COLOR.school },
];
