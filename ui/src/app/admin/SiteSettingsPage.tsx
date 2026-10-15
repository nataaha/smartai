/**
 * Administration → Platform settings: where `#/` goes, the platform name and the
 * texts of the public pages. Shared by every organisation, so only platform
 * administrators (admins of a global organisation) see this page; the server
 * checks that again and accepts plain text only.
 */
import { useEffect, useState, type FormEvent } from "react";
import { buttonClass, inputClass, primaryButtonClass } from "../../forms/context";
import { DEFAULT_SITE, useSite, useSiteMe, useUpdateSite, type LandingPage, type SiteSettings } from "../../site";
import { Card, EmptyState, ErrorNote, Icon, ICON, Loading, PageHeader, TimeAgo } from "../workspace/ui";
import { Field, Section, Segmented } from "./parts";

type TextKey = Exclude<keyof SiteSettings, "landing_page">;

/** Mirrors the limits in `smartai/server/site/schemas.py`. */
const TEXTS: { key: TextKey; label: string; max: number; multiline?: boolean; placeholder: string; hint?: string }[] = [
  { key: "platform_name", label: "Platform name", max: 60, placeholder: DEFAULT_SITE.platform_name, hint: "In the logo, the sign-in title and the browser tab." },
  { key: "tagline", label: "Tagline", max: 80, placeholder: "Bombeke Beyond Data platform", hint: "The small line above the landing page headline." },
  { key: "hero_title", label: "Headline", max: 120, placeholder: "Map your infrastructure." },
  { key: "hero_highlight", label: "Highlighted words", max: 80, placeholder: "Plan what comes next.", hint: "Shown after the headline, in colour." },
  { key: "hero_text", label: "Introduction", max: 500, multiline: true, placeholder: "What the platform does, in a sentence or two." },
  { key: "login_headline", label: "Sign-in headline", max: 120, placeholder: "Every facility, network and plan — on one live map." },
  { key: "login_message", label: "Sign-in message", max: 300, multiline: true, placeholder: "Sign in with your organisation account to open the planning workspace." },
  {
    key: "login_notice",
    label: "Sign-in notice",
    max: 300,
    multiline: true,
    placeholder: "e.g. Planned maintenance on Saturday 08:00–10:00.",
    hint: "Highlighted above the sign-in and registration forms. Leave empty to hide it.",
  },
];

const LANDING_OPTIONS: { value: LandingPage; label: string }[] = [
  { value: "landing", label: "Landing page (/)" },
  { value: "login", label: "Sign-in (/login)" },
];

function TextField({ spec, value, onChange }: { spec: (typeof TEXTS)[number]; value: string; onChange: (value: string) => void }) {
  const id = `site-${spec.key}`;
  const props = {
    id,
    className: inputClass,
    value,
    maxLength: spec.max,
    placeholder: spec.placeholder,
    required: spec.key === "platform_name",
    onChange: (event: { target: { value: string } }) => onChange(event.target.value),
  };
  return (
    <Field
      label={spec.label}
      htmlFor={id}
      hint={
        <span className="flex justify-between gap-3">
          <span>{spec.hint ?? (spec.key === "platform_name" ? "" : "Leave empty for the built-in text.")}</span>
          <span className="shrink-0 tabular-nums">
            {value.length}/{spec.max}
          </span>
        </span>
      }
    >
      {spec.multiline ? <textarea rows={3} {...props} /> : <input {...props} />}
    </Field>
  );
}

function SettingsForm({ initial }: { initial: SiteSettings }) {
  const [values, setValues] = useState(initial);
  const update = useUpdateSite();
  useEffect(() => setValues(initial), [initial]);
  const dirty = (Object.keys(values) as (keyof SiteSettings)[]).some((key) => values[key] !== initial[key]);
  const set = <K extends keyof SiteSettings>(key: K, value: SiteSettings[K]) => setValues((current) => ({ ...current, [key]: value }));

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    update.mutate(values);
  }

  return (
    <form onSubmit={onSubmit} className="space-y-6">
      <Card className="space-y-5 p-5">
        <Section title="Start page" description="Where visitors land when they open the app's address.">
          <Segmented label="Start page" value={values.landing_page} options={LANDING_OPTIONS} onChange={(value) => set("landing_page", value)} />
          <p className="text-xs text-slate-500">
            {values.landing_page === "login"
              ? "Visitors go straight to sign-in; people already signed in go to their workspace. The landing page is not shown."
              : "Visitors see the landing page, with links to sign in and register."}
          </p>
        </Section>
        <Section title="Branding" description="Plain text only: no HTML, links or images.">
          <div className="grid gap-4">
            {TEXTS.slice(0, 1).map((spec) => (
              <TextField key={spec.key} spec={spec} value={values[spec.key]} onChange={(value) => set(spec.key, value)} />
            ))}
          </div>
        </Section>
        <Section title="Landing page" description="The first section of the landing page.">
          <div className="grid gap-4 sm:grid-cols-2">
            {TEXTS.slice(1, 4).map((spec) => (
              <TextField key={spec.key} spec={spec} value={values[spec.key]} onChange={(value) => set(spec.key, value)} />
            ))}
          </div>
          <TextField spec={TEXTS[4]} value={values.hero_text} onChange={(value) => set("hero_text", value)} />
        </Section>
        <Section title="Sign-in page" description="The panel beside the sign-in form, and an optional notice.">
          {TEXTS.slice(5).map((spec) => (
            <TextField key={spec.key} spec={spec} value={values[spec.key]} onChange={(value) => set(spec.key, value)} />
          ))}
        </Section>
      </Card>
      <ErrorNote error={update.error} />
      <div className="flex flex-wrap items-center gap-3">
        <button type="submit" className={primaryButtonClass} disabled={!dirty || update.isPending}>
          {update.isPending ? "Saving…" : "Save settings"}
        </button>
        <button type="button" className={buttonClass} disabled={!dirty || update.isPending} onClick={() => setValues(initial)}>
          Discard changes
        </button>
        {update.isSuccess && !dirty && (
          <span role="status" className="text-sm text-emerald-700">
            Saved.
          </span>
        )}
      </div>
    </form>
  );
}

export function SiteSettingsPage() {
  const me = useSiteMe();
  const { site, isLoading } = useSite();
  if (me.isLoading || isLoading) return <Loading />;
  if (me.error) return <ErrorNote error={me.error} />;
  if (!me.data?.can_edit) {
    return <EmptyState title="Only platform administrators change these settings">They apply to every organisation, before anyone signs in. Ask for the <code>settings-admin</code> role.</EmptyState>;
  }
  return (
    <div>
      <PageHeader
        eyebrow={
          <span className="inline-flex items-center gap-1.5">
            <Icon d={ICON.settings} className="size-3.5" /> Administration
          </span>
        }
        title="Platform settings"
        description={
          <>
            The start page, the platform name and the texts of the public pages, for every organisation.
            {me.data.updated_at && (
              <>
                {" "}
                Last changed <TimeAgo value={me.data.updated_at} />
                {me.data.updated_by && <> by {me.data.updated_by}</>}.
              </>
            )}
          </>
        }
      />
      <SettingsForm initial={site} />
    </div>
  );
}
