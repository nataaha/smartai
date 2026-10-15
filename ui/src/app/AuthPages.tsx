import { useState, type FormEvent, type ReactNode } from "react";
import { AuthApiError, forgotPasswordUrl, loginWithPassword, register, startSso } from "../auth/api";
import { inputClass, primaryButtonClass } from "../forms/context";
import { useSite } from "../site";
import { Brand } from "./landing/Landing";
import { InfraMap } from "./landing/InfraMap";
import { overviewHref, loginHref, navigate } from "./router";

function AuthLayout({ title, subtitle, children }: { title: string; subtitle: ReactNode; children: ReactNode }) {
  const { site } = useSite();
  return (
    <div className="grid min-h-screen bg-white lg:grid-cols-2">
      <div className="flex flex-col px-4 py-6 sm:px-10">
        <Brand />
        <div className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center py-10">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
          <p className="mt-2 text-sm text-slate-600">{subtitle}</p>
          {site.login_notice && (
            <p role="note" className="mt-6 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm whitespace-pre-line text-amber-800">
              {site.login_notice}
            </p>
          )}
          <div className="mt-8">{children}</div>
        </div>
      </div>
      <aside className="relative hidden overflow-hidden bg-slate-950 lg:block">
        <InfraMap cover className="absolute inset-0 h-full w-full opacity-80" />
        <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-slate-950 via-slate-950/80 to-transparent p-10 pt-32">
          <p className="max-w-md text-xl font-semibold text-balance text-white">{site.login_headline || "Every facility, network and plan — on one live map."}</p>
          <p className="mt-2 max-w-md text-sm whitespace-pre-line text-slate-300">
            {site.login_message || "Sign in with your organisation account to open the planning workspace."}
          </p>
        </div>
      </aside>
    </div>
  );
}

function ErrorNote({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
      {error}
    </p>
  );
}

function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="block text-sm font-medium text-slate-700">
      {label}
      <div className="mt-1.5">{children}</div>
      {hint && <span className="mt-1 block text-xs font-normal text-slate-500">{hint}</span>}
    </label>
  );
}

const messageOf = (error: unknown) =>
  error instanceof AuthApiError && error.code === "account_pending"
    ? "Your account is waiting for approval. You can sign in once an administrator activates it."
    : error instanceof Error
      ? error.message
      : "Something went wrong.";

/** Only hash routes inside this app, so `?next=` cannot send the user elsewhere. */
const safeReturn = (next?: string) => (next && next.startsWith("#/") ? next : overviewHref);

export function LoginPage({ returnTo, notice }: { returnTo?: string; notice?: string | null }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(notice ?? null);
  const { site } = useSite();

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await loginWithPassword(username.trim(), password);
      navigate(safeReturn(returnTo));
    } catch (caught) {
      setError(caught instanceof AuthApiError && caught.status === 401 ? "Incorrect username or password." : messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  async function onForgot() {
    setError(null);
    try {
      window.location.assign(await forgotPasswordUrl());
    } catch (caught) {
      setError(messageOf(caught));
    }
  }

  return (
    <AuthLayout
      title={`Sign in to ${site.platform_name}`}
      subtitle={
        <>
          New here?{" "}
          <a href="#/register" className="font-medium text-indigo-600 hover:text-indigo-500">
            Create an account
          </a>
        </>
      }
    >
      <div className="space-y-6">
        <button
          type="button"
          onClick={() => startSso(safeReturn(returnTo))}
          className="flex w-full items-center justify-center gap-2 rounded-md bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-slate-800 focus:ring-2 focus:ring-slate-400 focus:outline-none"
        >
          <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3" />
          </svg>
          Continue with single sign-on
        </button>

        <div className="flex items-center gap-3 text-xs text-slate-400">
          <span className="h-px flex-1 bg-slate-200" />
          or with your password
          <span className="h-px flex-1 bg-slate-200" />
        </div>

        <form className="space-y-4" onSubmit={onSubmit}>
          <Field label="Username or email">
            <input className={inputClass} autoComplete="username" required value={username} onChange={(e) => setUsername(e.target.value)} />
          </Field>
          <Field label="Password">
            <input type="password" className={inputClass} autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
          <div className="flex justify-end">
            <button type="button" onClick={onForgot} className="text-sm font-medium text-indigo-600 hover:text-indigo-500">
              Forgot password?
            </button>
          </div>
          <ErrorNote error={error} />
          <button type="submit" className={`${primaryButtonClass} w-full py-2.5`} disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </div>
    </AuthLayout>
  );
}

export function RegisterPage() {
  const [values, setValues] = useState({ name: "", email: "", phone: "", password: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const set = (key: keyof typeof values) => (event: { target: { value: string } }) =>
    setValues((current) => ({ ...current, [key]: event.target.value }));

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await register(values);
      setDone(true);
    } catch (caught) {
      setError(caught instanceof AuthApiError && caught.status === 409 ? "An account with this email already exists." : messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <AuthLayout title="Check your email" subtitle={<>We sent a verification link to <strong>{values.email}</strong>.</>}>
        <div className="space-y-4 text-sm text-slate-600">
          <p>Confirm your address, then an administrator assigns your role and area. You can sign in once your account is active.</p>
          <a href={loginHref()} className={`${primaryButtonClass} w-full py-2.5`}>
            Back to sign in
          </a>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title="Create your account"
      subtitle={
        <>
          Already have one?{" "}
          <a href={loginHref()} className="font-medium text-indigo-600 hover:text-indigo-500">
            Sign in
          </a>
        </>
      }
    >
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field label="Full name">
          <input className={inputClass} autoComplete="name" required maxLength={100} value={values.name} onChange={set("name")} />
        </Field>
        <Field label="Email">
          <input type="email" className={inputClass} autoComplete="email" required value={values.email} onChange={set("email")} />
        </Field>
        <Field label="Phone (optional)" hint="International format, e.g. +256700000000">
          <input type="tel" className={inputClass} autoComplete="tel" pattern="\+\d{7,15}" value={values.phone} onChange={set("phone")} />
        </Field>
        <Field label="Password" hint="At least 10 characters, including a digit">
          <input
            type="password"
            className={inputClass}
            autoComplete="new-password"
            required
            minLength={10}
            maxLength={128}
            pattern=".*\d.*"
            value={values.password}
            onChange={set("password")}
          />
        </Field>
        <ErrorNote error={error} />
        <button type="submit" className={`${primaryButtonClass} w-full py-2.5`} disabled={busy}>
          {busy ? "Creating account…" : "Create account"}
        </button>
      </form>
    </AuthLayout>
  );
}
