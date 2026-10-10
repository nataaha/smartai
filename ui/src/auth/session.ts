/**
 * The signed-in session, kept in localStorage so a reload stays signed in.
 *
 * Two kinds of token reach the UI from the `/auth` router:
 * - `password`: `POST /auth/login/password` issues this API's own token
 *   (refreshed with the access token itself);
 * - `sso`: Casdoor's token, from `GET /auth/login` -> Casdoor -> `POST /auth/callback`
 *   (refreshed with Casdoor's refresh token).
 * Both are accepted as a bearer token by `/forms` and `/auth/account`.
 */
import { useSyncExternalStore } from "react";

export type Claims = {
  sub?: string;
  name?: string;
  displayName?: string;
  email?: string;
  preferred_username?: string;
  roles?: unknown[];
  org?: string;
  [key: string]: unknown;
};

export type Session = {
  kind: "password" | "sso";
  accessToken: string;
  refreshToken?: string;
  /** Epoch milliseconds. */
  expiresAt?: number;
  claims: Claims;
};

const KEY = "smartai.session";
const listeners = new Set<() => void>();

function read(): Session | null {
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

let current: Session | null = read();

export const getSession = (): Session | null => current;

export function setSession(session: Session | null): void {
  current = session;
  try {
    if (session) localStorage.setItem(KEY, JSON.stringify(session));
    else localStorage.removeItem(KEY);
  } catch {
    // Private mode / blocked storage: the session lives for this page only.
  }
  for (const notify of listeners) notify();
}

function subscribe(notify: () => void) {
  listeners.add(notify);
  const onStorage = (event: StorageEvent) => {
    if (event.key !== KEY) return;
    current = read();
    notify();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(notify);
    window.removeEventListener("storage", onStorage);
  };
}

export function useSession(): Session | null {
  return useSyncExternalStore(subscribe, getSession);
}

export function displayName(claims: Claims): string {
  const name = claims.displayName ?? claims.name ?? claims.preferred_username ?? claims.email ?? claims.sub;
  return typeof name === "string" && name ? name : "Signed in";
}
