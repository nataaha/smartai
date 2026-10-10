/** Client for the FastAPI `/auth` router (`smartai/auth/router.py`). */
import { getSession, setSession, type Claims, type Session } from "./session";

const base = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");

const SSO_STATE = "smartai.sso.state";
const SSO_RETURN = "smartai.sso.return";

export class AuthApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** e.g. `account_pending` (403 from the password login). */
    readonly code?: string,
  ) {
    super(message);
    this.name = "AuthApiError";
  }
}

async function toError(response: Response): Promise<AuthApiError> {
  let body: { detail?: unknown; code?: string } = {};
  try {
    body = await response.json();
  } catch {
    // Not JSON (a proxy error page): fall through to the status text.
  }
  const { detail, code } = body;
  let message = "";
  if (typeof detail === "string") message = detail;
  else if (Array.isArray(detail)) {
    // FastAPI validation errors: "Value error, password must be ..." -> "password must be ...".
    message = detail.map((item) => String(item?.msg ?? "").replace(/^Value error, /, "")).filter(Boolean).join("; ");
  } else if (detail && typeof detail === "object") {
    const { error, message: text } = detail as { error?: string; message?: string };
    message = text ?? error ?? "";
  }
  if (!message) {
    message =
      response.status >= 500
        ? "The authentication service is unavailable. Try again shortly."
        : response.statusText || `Request failed (${response.status})`;
  }
  return new AuthApiError(response.status, message, code);
}

async function call<T>(path: string, init: RequestInit = {}, token?: string): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response: Response;
  try {
    response = await fetch(`${base}${path}`, { credentials: "include", ...init, headers });
  } catch {
    throw new AuthApiError(0, "Cannot reach the server. Check your connection.");
  }
  if (!response.ok) throw await toError(response);
  return response.json() as Promise<T>;
}

const expiry = (expiresIn: unknown): number | undefined =>
  typeof expiresIn === "number" && expiresIn > 0 ? Date.now() + expiresIn * 1000 : undefined;

/** `TokenResponse` of the password login and of its refresh. */
type TokenResponse = { access_token: string; expires_in: number; claims: Claims };

/** What `POST /auth/callback` answers to the web (Casdoor) code exchange. */
type WebCallbackResponse = {
  token?: string;
  refresh_token?: string;
  expires_in?: number;
  claims?: Claims;
};

export async function loginWithPassword(username: string, password: string): Promise<Session> {
  const token = await call<TokenResponse>("/auth/login/password", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  const session: Session = {
    kind: "password",
    accessToken: token.access_token,
    expiresAt: expiry(token.expires_in),
    claims: token.claims,
  };
  setSession(session);
  return session;
}

/** Where Casdoor sends the browser back: this page, without the hash route. */
const redirectUri = () => `${window.location.origin}${window.location.pathname}`;

/** Leaves the page for Casdoor's sign-in, via `GET /auth/login`. */
export function startSso(returnTo = "#/app"): void {
  const state = crypto.randomUUID();
  sessionStorage.setItem(SSO_STATE, state);
  sessionStorage.setItem(SSO_RETURN, returnTo);
  const query = new URLSearchParams({ redirect_uri: redirectUri(), state });
  window.location.assign(`${base}/auth/login?${query}`);
}

let pendingCallback: Promise<string> | null = null;

/**
 * Finishes a Casdoor sign-in when the page was opened with `?code=&state=`.
 * Resolves to the hash route to continue at, or null when there was nothing to do.
 * Single-flight: a Casdoor code can only be exchanged once.
 */
export function completeSsoIfPresent(): Promise<string> | null {
  if (pendingCallback) return pendingCallback;
  const params = new URLSearchParams(window.location.search);
  const code = params.get("code");
  if (!code) return null;
  const state = params.get("state") ?? "";

  pendingCallback = (async () => {
    // Drop ?code=&state= from the address bar whatever happens.
    window.history.replaceState(null, "", redirectUri() + window.location.hash);
    const expected = sessionStorage.getItem(SSO_STATE);
    const returnTo = sessionStorage.getItem(SSO_RETURN) ?? "#/app";
    sessionStorage.removeItem(SSO_STATE);
    sessionStorage.removeItem(SSO_RETURN);
    if (!expected || expected !== state) {
      throw new AuthApiError(400, "The sign-in response did not match this browser. Please sign in again.");
    }
    const result = await call<WebCallbackResponse>("/auth/callback", {
      method: "POST",
      body: JSON.stringify({ code, state }),
    });
    if (!result.token) throw new AuthApiError(401, "Authentication failed.");
    setSession({
      kind: "sso",
      accessToken: result.token,
      refreshToken: result.refresh_token,
      expiresAt: expiry(result.expires_in),
      claims: result.claims ?? {},
    });
    return returnTo;
  })();
  return pendingCallback;
}

export type Registration = { name: string; email: string; phone?: string; password: string };

/** Creates a pending account; the user verifies their email, then an admin activates it. */
export async function register(registration: Registration): Promise<void> {
  await call("/auth/register", {
    method: "POST",
    body: JSON.stringify({ ...registration, phone: registration.phone || null }),
  });
}

/** Casdoor's password-reset page. */
export async function forgotPasswordUrl(): Promise<string> {
  return (await call<{ forgot_url: string }>("/auth/forgot")).forgot_url;
}

async function refresh(session: Session): Promise<Session | null> {
  if (session.kind === "password") {
    const token = await call<TokenResponse>("/auth/refresh", {
      method: "POST",
      body: JSON.stringify({ token: session.accessToken }),
    });
    return { ...session, accessToken: token.access_token, expiresAt: expiry(token.expires_in), claims: token.claims };
  }
  if (!session.refreshToken) return null;
  const result = await call<{ access_token?: unknown }>("/auth/refresh", {
    method: "POST",
    body: JSON.stringify({ token: session.refreshToken }),
  });
  // Casdoor's refresh answer comes back as-is: a token string or its token object.
  const token = result.access_token as string | { access_token?: string; refresh_token?: string; expires_in?: number };
  if (typeof token === "string") return { ...session, accessToken: token, expiresAt: undefined };
  if (!token?.access_token) return null;
  return {
    ...session,
    accessToken: token.access_token,
    refreshToken: token.refresh_token ?? session.refreshToken,
    expiresAt: expiry(token.expires_in),
  };
}

let refreshing: Promise<Session | null> | null = null;

/** The bearer token for API calls, refreshed shortly before it expires. */
export async function getAccessToken(): Promise<string | null> {
  const session = getSession();
  if (!session) return import.meta.env.VITE_API_TOKEN || null;
  if (!session.expiresAt || session.expiresAt - 30_000 > Date.now()) return session.accessToken;
  refreshing ??= refresh(session)
    .catch(() => null)
    .then((next) => {
      setSession(next);
      return next;
    })
    .finally(() => {
      refreshing = null;
    });
  return (await refreshing)?.accessToken ?? null;
}

/** Signs out here and on the server (session revoked, or Casdoor session cleared). */
export async function logout(): Promise<void> {
  const session = getSession();
  setSession(null);
  if (!session) return;
  try {
    if (session.kind === "password") {
      await call("/auth/sessions/revoke", { method: "POST" }, session.accessToken);
    } else {
      await call("/auth/logout", { method: "POST" }, session.accessToken);
    }
  } catch {
    // Already signed out locally; an expired session needs no revoking.
  }
}

export type DirectoryEntry = { name: string; displayName?: string | null };

/** `GET /auth/directory`: the roles and groups of the caller's Casdoor organisation. */
export type Directory = {
  organization?: string | null;
  roles: DirectoryEntry[];
  groups: DirectoryEntry[];
  /** Roles carried by this API's own (password sign-in) tokens. */
  appRoles: string[];
  /** False when Casdoor could not be reached: names are typed by hand. */
  available: boolean;
};

/** Form designers only. Roles, groups and memberships are managed in Casdoor. */
export async function getDirectory(): Promise<Directory> {
  return call<Directory>("/auth/directory", {}, (await getAccessToken()) ?? undefined);
}
