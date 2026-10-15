import type { ReactNode } from "react";
import { useSession } from "../../auth/session";
import { useSite } from "../../site";
import { overviewHref, loginHref } from "../router";
import { InfraMap, SITE_LEGEND } from "./InfraMap";

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={d} />
    </svg>
  );
}

const ICONS = {
  map: "M9 4 3 6v14l6-2 6 2 6-2V4l-6 2-6-2Zm0 0v14m6-12v14",
  plan: "M4 19h16M6 16V9m6 7V5m6 11v-4",
  form: "M8 4h8l3 3v13H5V4h3Zm0 6h8m-8 4h8m-8 4h5",
  stream: "M4 7h10m0 0-3-3m3 3-3 3M20 17H10m0 0 3-3m-3 3 3 3",
  ai: "M12 3v3m0 12v3M3 12h3m12 0h3M6 6l2 2m8 8 2 2M6 18l2-2m8-8 2-2M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z",
  shield: "M12 3 5 6v6c0 4 3 7.5 7 9 4-1.5 7-5 7-9V6l-7-3Zm-3 9 2 2 4-4",
};

const FEATURES: { icon: keyof typeof ICONS; title: string; body: string }[] = [
  {
    icon: "map",
    title: "Infrastructure maps",
    body: "Layer health facilities, water points, schools, roads and power lines on one map, with catchments and service coverage drawn from live data.",
  },
  {
    icon: "plan",
    title: "Scenario planning",
    body: "Compare where the next clinic, borehole or line extension closes the most gaps — and see the effect on coverage before committing budget.",
  },
  {
    icon: "form",
    title: "Field data capture",
    body: "Versioned forms with rules, image uploads and approval workflows, so site assessments arrive validated and geo-referenced.",
  },
  {
    icon: "stream",
    title: "Connected sources",
    body: "DHIS2, REST, SQL and Kafka feeds stream into an Iceberg and ClickHouse lakehouse, kept current on a schedule — no manual exports.",
  },
  {
    icon: "ai",
    title: "Ask in plain language",
    body: "Query indicators and assets in natural language; vector search finds the right documents, sites and records across sources.",
  },
  {
    icon: "shield",
    title: "Governed by design",
    body: "Single sign-on, role-based permissions per form and transition, and an audit trail of every change and approval.",
  },
];

const steps = (name: string) => [
  { title: "Connect", body: `Point ${name} at DHIS2, registries and field forms. Data lands in the lakehouse, deduplicated and validated.` },
  { title: "Map", body: "Every asset and indicator becomes a layer. Filter by district, status or condition and spot the gaps." },
  { title: "Plan", body: "Draft interventions, route them through review and approval, and track delivery against the plan." },
];

const USE_CASES = [
  { tag: "Health", title: "Facility coverage", body: "Find the communities beyond a 5 km walk to care and rank sites for new health centres." },
  { tag: "WASH", title: "Water & sanitation", body: "Track functionality of boreholes and taps, and schedule repairs where downtime hurts most." },
  { tag: "Energy & transport", title: "Networks", body: "Plan grid extensions and road works around the facilities and schools they serve." },
];

const SOURCES = ["DHIS2", "Kafka", "Apache Iceberg", "ClickHouse", "OpenSearch", "Milvus", "Temporal", "Casdoor SSO"];

function SectionHeading({ eyebrow, title, children }: { eyebrow: string; title: string; children?: ReactNode }) {
  return (
    <div className="mx-auto max-w-2xl text-center">
      <p className="text-sm font-semibold tracking-wide text-indigo-600 uppercase">{eyebrow}</p>
      <h2 className="mt-2 text-3xl font-semibold tracking-tight text-balance text-slate-900 sm:text-4xl">{title}</h2>
      {children && <p className="mt-4 text-base text-pretty text-slate-600">{children}</p>}
    </div>
  );
}

export function Brand({ dark = false }: { dark?: boolean }) {
  const { site } = useSite();
  return (
    <a href="#/" className={`flex items-center gap-2 font-semibold ${dark ? "text-white" : "text-slate-900"}`}>
      <span className="grid size-8 place-items-center rounded-lg bg-gradient-to-br from-indigo-500 to-emerald-400 text-white shadow-sm">
        <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <path d="M4 18 9 9l4 6 3-4 4 7" />
          <circle cx="9" cy="9" r="1.5" fill="currentColor" />
        </svg>
      </span>
      <span className="truncate">{site.platform_name}</span>
    </a>
  );
}

function Nav() {
  const session = useSession();
  return (
    <header className="absolute inset-x-0 top-0 z-10">
      <nav className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-5 sm:px-6">
        <Brand dark />
        <div className="hidden items-center gap-8 text-sm text-slate-300 md:flex">
          <a href="#features" onClick={scrollTo("features")} className="hover:text-white">Platform</a>
          <a href="#how" onClick={scrollTo("how")} className="hover:text-white">How it works</a>
          <a href="#use-cases" onClick={scrollTo("use-cases")} className="hover:text-white">Use cases</a>
        </div>
        {session ? (
          <a href={overviewHref} className="rounded-md bg-white px-4 py-2 text-sm font-medium text-slate-900 shadow-sm hover:bg-slate-100">
            Open workspace
          </a>
        ) : (
          <div className="flex items-center gap-2">
            <a href={loginHref()} className="rounded-md px-3 py-2 text-sm font-medium text-slate-200 hover:text-white">
              Sign in
            </a>
            <a href="#/register" className="rounded-md bg-white px-4 py-2 text-sm font-medium text-slate-900 shadow-sm hover:bg-slate-100">
              Get started
            </a>
          </div>
        )}
      </nav>
    </header>
  );
}

/** In-page anchors scroll without touching the hash, which the router owns. */
const scrollTo = (id: string) => (event: { preventDefault: () => void }) => {
  event.preventDefault();
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth" });
};

function Hero() {
  const session = useSession();
  const { site } = useSite();
  // Empty settings keep the built-in texts; a custom headline without a highlight shows alone.
  const title = site.hero_title || "Map your infrastructure.";
  const highlight = site.hero_title ? site.hero_highlight : site.hero_highlight || "Plan what comes next.";
  return (
    <section className="relative overflow-hidden bg-slate-950 pt-28 pb-20 sm:pt-36">
      <div aria-hidden="true" className="pointer-events-none absolute -top-40 left-1/2 h-[36rem] w-[60rem] -translate-x-1/2 rounded-full bg-indigo-600/20 blur-3xl" />
      <div className="relative mx-auto grid max-w-6xl items-center gap-12 px-4 sm:px-6 lg:grid-cols-[1fr_1.15fr]">
        <div>
          <p className="inline-flex items-center gap-2 rounded-full border border-indigo-400/30 bg-indigo-400/10 px-3 py-1 text-xs font-medium text-indigo-200">
            <span className="size-1.5 rounded-full bg-emerald-400" />
            {site.tagline || "Bombeke Beyond Data platform"}
          </p>
          <h1 className="mt-6 text-4xl font-semibold tracking-tight text-balance text-white sm:text-5xl lg:text-6xl">
            {title}
            {highlight && (
              <>
                {" "}
                <span className="bg-gradient-to-r from-indigo-300 via-sky-300 to-emerald-300 bg-clip-text text-transparent">{highlight}</span>
              </>
            )}
          </h1>
          <p className="mt-6 max-w-xl text-lg whitespace-pre-line text-pretty text-slate-300">
            {site.hero_text ||
              `${site.platform_name} brings facility registries, field assessments and service data onto one live map — so planners can see the gaps, weigh the options and move projects from proposal to approval in one place.`}
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <a
              href={session ? overviewHref : "#/register"}
              className="rounded-md bg-indigo-500 px-5 py-3 text-sm font-semibold text-white shadow-lg shadow-indigo-500/25 hover:bg-indigo-400 focus:ring-2 focus:ring-indigo-300 focus:outline-none"
            >
              {session ? "Open workspace" : "Start planning"}
            </a>
            {!session && (
              <a
                href={loginHref()}
                className="rounded-md border border-white/15 bg-white/5 px-5 py-3 text-sm font-semibold text-white hover:bg-white/10 focus:ring-2 focus:ring-white/30 focus:outline-none"
              >
                Sign in
              </a>
            )}
          </div>
          <dl className="mt-10 grid max-w-md grid-cols-3 gap-6 border-t border-white/10 pt-6 text-sm">
            {[
              ["Live", "data from source systems"],
              ["One map", "for every asset class"],
              ["Audited", "approvals end to end"],
            ].map(([value, label]) => (
              <div key={value}>
                <dt className="font-semibold text-white">{value}</dt>
                <dd className="mt-1 text-slate-400">{label}</dd>
              </div>
            ))}
          </dl>
        </div>

        <div className="relative">
          <div className="overflow-hidden rounded-2xl border border-white/10 bg-slate-900 shadow-2xl shadow-indigo-950/60 ring-1 ring-white/5">
            <div className="flex items-center gap-2 border-b border-white/10 px-4 py-2.5">
              <span className="size-2.5 rounded-full bg-slate-700" />
              <span className="size-2.5 rounded-full bg-slate-700" />
              <span className="size-2.5 rounded-full bg-slate-700" />
              <span className="ml-3 truncate text-xs text-slate-400">Western Region · Service coverage · 2026 plan</span>
            </div>
            <InfraMap className="block h-auto w-full" />
          </div>

          <div className="absolute -bottom-6 -left-4 hidden w-52 rounded-xl border border-white/10 bg-slate-900/90 p-4 text-xs text-slate-300 shadow-xl backdrop-blur sm:block">
            <p className="mb-2 font-semibold text-white">Layers</p>
            <ul className="space-y-1.5">
              {SITE_LEGEND.map((item) => (
                <li key={item.label} className="flex items-center gap-2">
                  <span className="size-2.5 rounded-full" style={{ backgroundColor: item.color }} />
                  {item.label}
                </li>
              ))}
              <li className="flex items-center gap-2">
                <span className="h-0.5 w-2.5 rounded bg-amber-500" />
                Roads
              </li>
            </ul>
          </div>

          <div className="absolute -top-5 -right-3 hidden w-56 rounded-xl border border-white/10 bg-slate-900/90 p-4 text-xs shadow-xl backdrop-blur sm:block">
            <p className="font-semibold text-white">Proposed: line extension</p>
            <p className="mt-1 text-slate-400">Reaches 2 water points and 1 school</p>
            <div className="mt-3 flex items-center justify-between text-slate-300">
              <span>Coverage</span>
              <span className="font-semibold text-emerald-300">68% → 81%</span>
            </div>
            <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-800">
              <div className="h-full w-[81%] rounded-full bg-gradient-to-r from-indigo-400 to-emerald-400" />
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

function Sources() {
  return (
    <section className="border-b border-slate-200 bg-white py-10">
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-center text-xs font-medium tracking-wide text-slate-500 uppercase">Works with the systems you already run</p>
        <ul className="mt-5 flex flex-wrap items-center justify-center gap-x-8 gap-y-3 text-sm font-semibold text-slate-400">
          {SOURCES.map((source) => (
            <li key={source}>{source}</li>
          ))}
        </ul>
      </div>
    </section>
  );
}

function Features() {
  return (
    <section id="features" className="scroll-mt-8 bg-white py-20 sm:py-24">
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <SectionHeading eyebrow="Platform" title="Everything between the data and the decision">
          One workspace for the map, the evidence behind it and the plan that comes out of it.
        </SectionHeading>
        <ul className="mt-14 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((feature) => (
            <li key={feature.title} className="group rounded-2xl border border-slate-200 bg-slate-50/60 p-6 transition hover:border-indigo-200 hover:bg-white hover:shadow-lg hover:shadow-indigo-100/50">
              <span className="grid size-10 place-items-center rounded-lg bg-indigo-600 text-white shadow-sm">
                <Icon d={ICONS[feature.icon]} />
              </span>
              <h3 className="mt-5 text-base font-semibold text-slate-900">{feature.title}</h3>
              <p className="mt-2 text-sm leading-6 text-slate-600">{feature.body}</p>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

function HowItWorks() {
  const { site } = useSite();
  return (
    <section id="how" className="scroll-mt-8 bg-slate-50 py-20 sm:py-24">
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <SectionHeading eyebrow="How it works" title="From scattered spreadsheets to an approved plan" />
        <ol className="mt-14 grid gap-6 md:grid-cols-3">
          {steps(site.platform_name).map((step, index) => (
            <li key={step.title} className="relative rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
              <span className="text-sm font-semibold text-indigo-600">0{index + 1}</span>
              <h3 className="mt-2 text-lg font-semibold text-slate-900">{step.title}</h3>
              <p className="mt-2 text-sm leading-6 text-slate-600">{step.body}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

function UseCases() {
  return (
    <section id="use-cases" className="scroll-mt-8 bg-white py-20 sm:py-24">
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <SectionHeading eyebrow="Use cases" title="Built for the teams that plan public infrastructure" />
        <ul className="mt-14 grid gap-6 md:grid-cols-3">
          {USE_CASES.map((useCase) => (
            <li key={useCase.title} className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
              <div className="h-1.5 bg-gradient-to-r from-indigo-500 via-sky-400 to-emerald-400" />
              <div className="p-6">
                <span className="rounded-full bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700">{useCase.tag}</span>
                <h3 className="mt-4 text-lg font-semibold text-slate-900">{useCase.title}</h3>
                <p className="mt-2 text-sm leading-6 text-slate-600">{useCase.body}</p>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

function CallToAction() {
  const session = useSession();
  return (
    <section className="bg-white px-4 pb-20 sm:px-6 sm:pb-24">
      <div className="relative mx-auto max-w-6xl overflow-hidden rounded-3xl bg-slate-950 px-6 py-14 text-center sm:px-12">
        <div aria-hidden="true" className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top,rgba(99,102,241,0.35),transparent_60%)]" />
        <h2 className="relative text-3xl font-semibold tracking-tight text-balance text-white sm:text-4xl">See your region on one map this week</h2>
        <p className="relative mx-auto mt-4 max-w-xl text-pretty text-slate-300">
          Create an account, connect a source and start capturing site assessments. An administrator activates new accounts.
        </p>
        <div className="relative mt-8 flex flex-wrap justify-center gap-3">
          <a href={session ? overviewHref : "#/register"} className="rounded-md bg-white px-5 py-3 text-sm font-semibold text-slate-900 hover:bg-slate-100">
            {session ? "Open workspace" : "Create an account"}
          </a>
          {!session && (
            <a href={loginHref()} className="rounded-md border border-white/20 px-5 py-3 text-sm font-semibold text-white hover:bg-white/10">
              Sign in
            </a>
          )}
        </div>
      </div>
    </section>
  );
}

export function Landing() {
  const { site } = useSite();
  return (
    <div className="bg-white">
      <Nav />
      <main>
        <Hero />
        <Sources />
        <Features />
        <HowItWorks />
        <UseCases />
        <CallToAction />
      </main>
      <footer className="border-t border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-8 text-sm text-slate-500 sm:px-6">
          <Brand />
          <p>© {new Date().getFullYear()} {site.platform_name} · Bombeke Beyond Data</p>
        </div>
      </footer>
    </div>
  );
}
