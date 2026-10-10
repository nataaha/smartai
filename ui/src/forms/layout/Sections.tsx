import { useState, type ReactNode } from "react";
import { get, useFormContext, useFormState } from "react-hook-form";
import { buttonClass, useFormRuntime } from "../context";
import type { UISection } from "../types";
import { Grid } from "./Grid";
import { SubformSection } from "./SubformSection";

const titleOf = (section: UISection) => section.title || section.id;

/**
 * The sections a form shows: its steps, or one untitled section with every field —
 * followed by a section for each sub-form link that no step shows.
 */
export function useSections(): UISection[] {
  const { definition, subforms } = useFormRuntime();
  const stepped = definition.ui.layout.type !== "grid" && definition.ui.steps.length > 0;
  const sections: UISection[] = stepped
    ? definition.ui.steps
    : [{ id: "form", fields: definition.ui.fields.map((field) => field.name) }];
  const placed = new Set(sections.map((section) => section.subform));
  const extra = subforms
    .filter((link) => !placed.has(link.id))
    .map((link): UISection => ({ id: `subform-${link.id}`, title: link.label || link.id, component: "subform", subform: link.id, fields: [] }));
  if (!extra.length) return sections;
  // A review step stays last.
  const review = sections.at(-1)?.component === "review" ? sections.slice(-1) : [];
  return [...sections.slice(0, sections.length - review.length), ...extra, ...review];
}

/** Whether any field of `section` has an error right now. */
function useSectionErrors(sections: UISection[]): boolean[] {
  const { errors } = useFormState();
  return sections.map((section) => section.fields.some((name) => get(errors, name)));
}

/** A read-only summary of the whole form, step by step (sub-form records as their lists). */
export function Review() {
  const sections = useSections().filter(
    (section) => section.component !== "review" && (section.fields.length || section.component === "subform"),
  );
  return (
    <div className="space-y-6">
      {sections.map((section) => (
        <section key={section.id} aria-label={titleOf(section)}>
          {section.title && <h4 className="mb-2 text-sm font-semibold text-slate-700">{section.title}</h4>}
          {section.component === "subform" ? <Subform section={section} /> : <Grid names={section.fields} display />}
        </section>
      ))}
    </div>
  );
}

function Subform({ section }: { section: UISection }) {
  const { subforms } = useFormRuntime();
  const link = subforms.find((item) => item.id === section.subform);
  return link ? <SubformSection link={link} /> : null;
}

function SectionBody({ section }: { section: UISection }) {
  return (
    <>
      {section.description && <p className="mb-4 text-sm text-slate-600">{section.description}</p>}
      {section.component === "review" ? (
        <Review />
      ) : section.component === "subform" ? (
        <Subform section={section} />
      ) : (
        <Grid names={section.fields} />
      )}
    </>
  );
}

/** Every section on one page — a grid form, or any form in view mode. */
export function Stacked() {
  const { readOnly } = useFormRuntime();
  const sections = useSections().filter((section) => !(readOnly && section.component === "review"));
  return (
    <div className="space-y-8">
      {sections.map((section) => (
        <section key={section.id} aria-label={titleOf(section)}>
          {section.title && <h3 className="mb-3 border-b border-slate-200 pb-2 text-base font-semibold text-slate-900">{section.title}</h3>}
          <SectionBody section={section} />
        </section>
      ))}
    </div>
  );
}

export function Tabs() {
  const sections = useSections();
  const withErrors = useSectionErrors(sections);
  const [active, setActive] = useState(0);
  return (
    <div>
      <div role="tablist" className="mb-5 flex gap-1 overflow-x-auto border-b border-slate-200">
        {sections.map((section, index) => (
          <button
            key={section.id}
            type="button"
            role="tab"
            id={`tab-${section.id}`}
            aria-selected={index === active}
            aria-controls={`panel-${section.id}`}
            onClick={() => setActive(index)}
            className="whitespace-nowrap border-b-2 border-transparent px-4 py-2 text-sm font-medium text-slate-600 hover:text-slate-900 aria-selected:border-indigo-600 aria-selected:text-indigo-700"
          >
            {titleOf(section)}
            {withErrors[index] && <span className="ml-1 text-red-600" aria-label="has errors">●</span>}
          </button>
        ))}
      </div>
      {sections.map((section, index) => (
        <div key={section.id} role="tabpanel" id={`panel-${section.id}`} aria-labelledby={`tab-${section.id}`} hidden={index !== active}>
          {(index === active || section.component !== "review") && <SectionBody section={section} />}
        </div>
      ))}
    </div>
  );
}

/**
 * One step at a time. "Next" validates the fields of the current step; the last
 * step shows `submit`. `step`/`onStep` let the form jump to the step with an error.
 */
export function Stepper({ step, onStep, submit }: { step: number; onStep: (step: number) => void; submit: ReactNode }) {
  const sections = useSections();
  const withErrors = useSectionErrors(sections);
  const { hidden } = useFormRuntime();
  const { trigger } = useFormContext();
  const current = Math.min(step, sections.length - 1);
  const section = sections[current];
  const last = current === sections.length - 1;

  async function next() {
    const visible = section.fields.filter((name) => !hidden.has(name));
    if (!visible.length || (await trigger(visible, { shouldFocus: true }))) onStep(current + 1);
  }

  return (
    <div>
      <ol className="mb-6 flex flex-wrap gap-x-2 gap-y-2" aria-label="Steps">
        {sections.map((item, index) => (
          <li key={item.id} className="flex items-center gap-2">
            <button
              type="button"
              // Going back is free; going forward goes through "Next" and its validation.
              disabled={index > current}
              aria-current={index === current ? "step" : undefined}
              onClick={() => onStep(index)}
              className="flex items-center gap-2 rounded-full border border-slate-300 bg-white py-1 pl-1 pr-3 text-sm text-slate-600 disabled:opacity-60 aria-[current=step]:border-indigo-600 aria-[current=step]:bg-indigo-50 aria-[current=step]:font-semibold aria-[current=step]:text-indigo-800"
            >
              <span
                data-error={withErrors[index]}
                className="flex size-6 items-center justify-center rounded-full bg-slate-200 text-xs font-semibold text-slate-700 data-[error=true]:bg-red-600 data-[error=true]:text-white"
              >
                {index < current && !withErrors[index] ? "✓" : index + 1}
              </span>
              {titleOf(item)}
            </button>
            {index < sections.length - 1 && <span className="hidden text-slate-300 sm:inline" aria-hidden>→</span>}
          </li>
        ))}
      </ol>

      <section aria-label={titleOf(section)}>
        <h3 className="mb-4 text-base font-semibold text-slate-900">{titleOf(section)}</h3>
        <SectionBody section={section} />
      </section>

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
        <button type="button" className={buttonClass} disabled={current === 0} onClick={() => onStep(current - 1)}>
          Back
        </button>
        {last ? (
          submit
        ) : (
          <button type="button" className={buttonClass} onClick={next}>
            Next
          </button>
        )}
      </div>
    </div>
  );
}
