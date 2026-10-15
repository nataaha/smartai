import { useEffect, useState } from "react";
import { completeSsoIfPresent } from "../auth/api";
import { useSession } from "../auth/session";
import { DEFAULT_SITE, useSite } from "../site";
import { AdminPage } from "./admin/AdminPage";
import { SiteSettingsPage } from "./admin/SiteSettingsPage";
import { BiSetupPage } from "./bi/BiSetupPage";
import { DashboardsPage } from "./bi/DashboardsPage";
import { LoginPage, RegisterPage } from "./AuthPages";
import { ConnectionDetailPage } from "./connections/ConnectionDetail";
import { ConnectionEditorPage } from "./connections/ConnectionEditor";
import { ConnectionListPage } from "./connections/ConnectionList";
import { DesignListPage } from "./designer/DesignList";
import { FormBuilderPage } from "./designer/FormBuilder";
import { FormPage } from "./FormPage";
import { Landing } from "./landing/Landing";
import { loginHref, navigate, overviewHref, useRoute, type Route } from "./router";
import { CatalogPage, FormDetailPage, OverviewPage } from "./workspace/FormPages";
import { Shell } from "./workspace/Shell";
import { InboxPage, SubmissionsPage } from "./workspace/WorkLists";

/** Finishes a Casdoor sign-in when Casdoor sent the browser back with `?code=`. */
function useSsoCallback(): { pending: boolean; error: string | null } {
  const [pending, setPending] = useState(() => new URLSearchParams(window.location.search).has("code"));
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const callback = completeSsoIfPresent();
    if (!callback) return;
    callback
      .then((returnTo) => navigate(returnTo))
      .catch((caught: unknown) => {
        setError(caught instanceof Error ? caught.message : "Sign-in failed.");
        navigate("#/login");
      })
      .finally(() => setPending(false));
  }, []);
  return { pending, error };
}

/** `#/`: the landing page, or — when the site settings say so — straight to sign-in (the workspace once signed in). */
function Home() {
  const { site, isLoading } = useSite();
  const session = useSession();
  const toLogin = !isLoading && site.landing_page === "login";
  useEffect(() => {
    // Replace, so Back does not land on `#/` and bounce forward again.
    if (toLogin) window.location.replace(session ? overviewHref : loginHref());
  }, [toLogin, session]);
  if (isLoading || toLogin) return <div className="min-h-screen bg-slate-950" aria-busy="true" />;
  return <Landing />;
}

/** The browser tab shows the platform name once an administrator has set one. */
function useDocumentTitle() {
  const { site } = useSite();
  useEffect(() => {
    if (site.platform_name !== DEFAULT_SITE.platform_name) document.title = site.platform_name;
  }, [site.platform_name]);
}

export function App() {
  const route = useRoute();
  const session = useSession();
  const sso = useSsoCallback();
  useDocumentTitle();

  if (sso.pending) {
    return (
      <div className="grid min-h-screen place-items-center bg-slate-950 text-sm text-slate-300" role="status">
        Signing you in…
      </div>
    );
  }

  switch (route.page) {
    case "home":
      return <Home />;
    case "register":
      return <RegisterPage />;
    case "login":
      return <LoginPage key={sso.error ?? ""} returnTo={route.returnTo} notice={sso.error} />;
  }

  // The workspace needs a session; send the user back here after signing in.
  if (!session && !import.meta.env.VITE_API_TOKEN) {
    return <LoginPage returnTo={window.location.hash} />;
  }
  return (
    <Shell route={route}>
      <WorkspacePage route={route} />
    </Shell>
  );
}

function WorkspacePage({ route }: { route: Route }) {
  switch (route.page) {
    case "inbox":
      return <InboxPage />;
    case "submissions":
      return <SubmissionsPage />;
    case "catalog":
      return <CatalogPage />;
    case "form-detail":
      return <FormDetailPage key={route.formId} formId={route.formId} />;
    case "form":
      return <FormPage key={route.formId} formId={route.formId} instanceId={route.instanceId} parentId={route.parentId} />;
    case "design":
      return <DesignListPage />;
    case "builder":
      return <FormBuilderPage key={route.formId ?? `new:${route.template ?? ""}`} formId={route.formId} template={route.template} tab={route.tab} parentOf={route.parentOf} />;
    case "connections":
      return <ConnectionListPage />;
    case "connection":
      return <ConnectionDetailPage key={route.connectionId} connectionId={route.connectionId} />;
    case "connection-editor":
      return (
        <ConnectionEditorPage
          key={route.connectionId ?? `new:${route.connectionType}`}
          connectionId={route.connectionId}
          connectionType={route.connectionType}
        />
      );
    case "admin":
      return <AdminPage section={route.section} item={route.item} />;
    case "site-settings":
      return <SiteSettingsPage />;
    case "dashboards":
      return <DashboardsPage slug={route.slug} />;
    case "bi-setup":
      return <BiSetupPage open={route.open} next={route.next} error={route.error} />;
    default:
      return <OverviewPage />;
  }
}
