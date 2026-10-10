import { useEffect, useMemo, useRef, useState } from "react";
import { FormProvider, get, useForm, useFormState, useWatch, type FieldErrors as RhfErrors } from "react-hook-form";
import {
  buttonClass,
  FormRuntimeProvider,
  primaryButtonClass,
  type ComponentRegistry,
  type FormRuntime,
} from "./context";
import { deepEqual, getPath, isEmpty } from "./expressions";
import "./forms.css";
import { Stacked, Stepper, Tabs } from "./layout/Sections";
import { defaultComponents } from "./registry";
import { applyRules, type RuleOptions } from "./rules";
import type { FieldErrors, FormMode, FormValues, RuntimeForm } from "./types";
import { createFormResolver, validateForm } from "./validation";

export type FormRendererProps = {
  /** The runtime projection from `GET /forms/{id}/runtime`. */
  definition: RuntimeForm;
  /** Initial values. Default: the data that came with the definition. */
  value?: FormValues;
  /** Default: the definition's mode; always read-only if the user may not edit. */
  mode?: FormMode;
  /** Called with the complete, valid data — cleaned, calculated, hidden fields removed. */
  onSubmit?: (data: FormValues) => void | Promise<void>;
  /** Called with the data as it stands; nothing is required of a draft. Omit to hide the button. */
  onSaveDraft?: (data: FormValues) => void | Promise<void>;
  /** Validation errors the server returned (`ApiError.fieldErrors`), shown on their fields. */
  errors?: FieldErrors | null;
  busy?: boolean;
  /** Extra or replacement field components, by `component` name. */
  components?: ComponentRegistry;
  submitLabel?: string;
};

/** Keeps calculated, defaulted and hidden fields in step with the values they depend on. */
function useRuleSync(definition: RuntimeForm, options: () => RuleOptions, methods: ReturnType<typeof useForm<FormValues>>) {
  const values = useWatch({ control: methods.control }) as FormValues;
  const { dirtyFields, isSubmitted } = useFormState({ control: methods.control });
  const dirty = Object.keys(dirtyFields).join("|");
  const result = useMemo(
    () => applyRules(definition.rules, values, { ...options(), dirty: new Set(dirty ? dirty.split("|") : []) }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [definition.rules, values, dirty],
  );

  useEffect(() => {
    const current = methods.getValues();
    const write = (target: string, value: unknown) =>
      methods.setValue(target, value ?? undefined, { shouldDirty: false, shouldValidate: isSubmitted });
    for (const rule of definition.rules) {
      if (rule.type !== "calculation" || rule.enabled === false || result.hidden.has(rule.target)) continue;
      const mode = rule.mode ?? "calculated";
      const mine = getPath(current, rule.target);
      const theirs = getPath(result.data, rule.target);
      if (mode === "calculated" && !deepEqual(mine, theirs)) write(rule.target, theirs);
      if (mode === "default" && isEmpty(mine) && !isEmpty(theirs)) write(rule.target, theirs);
    }
    // A field that gets hidden loses its value, as it will on the server.
    for (const target of result.hidden) {
      if (!isEmpty(getPath(current, target))) write(target, undefined);
    }
  }, [definition.rules, result, methods, isSubmitted]);

  return result;
}

function firstErrorStep(definition: RuntimeForm, errors: RhfErrors<FormValues>): number {
  return definition.ui.steps.findIndex((step) => step.fields.some((name) => get(errors, name)));
}

/** The first step holding one of `paths` (error paths such as `contacts.0.phone`). */
function stepOfPaths(definition: RuntimeForm, paths: string[]): number {
  const names = new Set(paths.map((path) => path.split(".")[0]));
  return definition.ui.steps.findIndex((step) => step.fields.some((name) => names.has(name.split(".")[0])));
}

/**
 * Renders a form from its runtime definition: React Hook Form for state, a Zod
 * schema generated from the JSON Schema for validation, the rule engine for
 * conditional and calculated fields, and the component registry for the controls.
 * Needs <QueryClientProvider>; forms with uploads or API lookups need <FormsProvider>.
 */
export function FormRenderer({
  definition,
  value,
  mode,
  onSubmit,
  onSaveDraft,
  errors: serverErrors,
  busy = false,
  components,
  submitLabel,
}: FormRendererProps) {
  const readOnly = (mode ?? definition.context.mode) === "view" || !definition.permissions.canEdit;
  const previous = definition.instance?.data ?? {};
  const ruleOptions = useRef<RuleOptions>({});
  ruleOptions.current = { previous, user: definition.context.user };

  const resolver = useMemo(() => createFormResolver(definition, () => ruleOptions.current), [definition]);
  const methods = useForm<FormValues>({
    defaultValues: value ?? definition.data ?? {},
    resolver,
    mode: "onTouched",
  });
  const rules = useRuleSync(definition, () => ruleOptions.current, methods);

  const [step, setStep] = useState(0);
  const [formError, setFormError] = useState<string>();
  // Sub-form sections save the form before records can be attached to it.
  const saveDraftRef = useRef<() => Promise<void>>(async () => undefined);

  // Errors from the server land on their fields; the rest go in the banner.
  useEffect(() => {
    if (!serverErrors) return setFormError(undefined);
    const known = new Set(definition.ui.fields.map((field) => field.name));
    const unplaced: string[] = [];
    for (const [path, messages] of Object.entries(serverErrors)) {
      if (known.has(path.split(".")[0])) methods.setError(path, { type: "server", message: messages.join(" ") });
      else unplaced.push(...messages);
    }
    setFormError(unplaced.join(" ") || undefined);
    const target = stepOfPaths(definition, Object.keys(serverErrors));
    if (target >= 0) setStep(target);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serverErrors]);

  const runtime = useMemo<FormRuntime>(
    () => ({
      definition,
      readOnly,
      hidden: rules.hidden,
      suggestions: rules.suggestions,
      components: { ...defaultComponents, ...components },
      fields: new Map(definition.ui.fields.map((field) => [field.name, field])),
      instanceId: definition.instance?.id,
      parentId: definition.instance?.parentId ?? definition.parent?.id ?? undefined,
      saveDraft: onSaveDraft ? () => saveDraftRef.current() : undefined,
      subforms: definition.subforms ?? [],
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [definition, readOnly, rules.hidden, rules.suggestions, components, Boolean(onSaveDraft)],
  );

  const submit = methods.handleSubmit(
    async (data) => {
      setFormError(undefined);
      await onSubmit?.(data);
    },
    (invalid) => {
      const target = firstErrorStep(definition, invalid);
      if (target >= 0) setStep(target);
    },
  );

  async function saveDraft() {
    const { data, errors } = validateForm(definition, methods.getValues(), { ...ruleOptions.current, strict: false });
    methods.clearErrors();
    setFormError(undefined);
    const paths = Object.keys(errors);
    if (paths.length) {
      for (const path of paths) methods.setError(path, { type: "draft", message: errors[path] });
      const target = stepOfPaths(definition, paths);
      if (target >= 0) setStep(target);
      return;
    }
    await onSaveDraft?.(data);
  }
  saveDraftRef.current = saveDraft;

  const layout = definition.ui.layout.type;
  const label = submitLabel ?? definition.ui.submitLabel ?? "Submit";
  const working = busy || methods.formState.isSubmitting;
  const actions = !readOnly && (
    <div className="flex flex-wrap gap-3">
      {onSaveDraft && (
        <button type="button" className={buttonClass} disabled={working} onClick={saveDraft}>
          Save draft
        </button>
      )}
      {onSubmit && definition.permissions.canSubmit && (
        <button type="submit" className={primaryButtonClass} disabled={working}>
          {working ? "Working…" : label}
        </button>
      )}
    </div>
  );

  return (
    <FormProvider {...methods}>
      <FormRuntimeProvider value={runtime}>
        <form onSubmit={submit} noValidate aria-label={definition.form.name} className="space-y-6">
          {formError && (
            <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
              {formError}
            </p>
          )}
          {readOnly || layout === "grid" ? (
            <Stacked />
          ) : layout === "tabs" ? (
            <Tabs />
          ) : (
            <Stepper step={step} onStep={setStep} submit={actions} />
          )}
          {!readOnly && layout !== "stepper" && <div className="border-t border-slate-200 pt-4">{actions}</div>}
          {!readOnly && layout === "stepper" && onSaveDraft && step < definition.ui.steps.length - 1 && (
            <div className="flex justify-end">
              <button type="button" className={buttonClass} disabled={working} onClick={saveDraft}>
                Save draft
              </button>
            </div>
          )}
        </form>
      </FormRuntimeProvider>
    </FormProvider>
  );
}
