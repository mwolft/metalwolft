import type { CustomerProfile } from "@/lib/customer-profile-client";
import { getApiBaseUrl } from "@/lib/api";

export const CUSTOMER_TOKEN_STORAGE_KEY = "mw_customer_token";
export const CUSTOMER_USER_STORAGE_KEY = "mw_customer_user";
export const CUSTOMER_SESSION_STORAGE_KEY = "mw_customer_session";
export const AUTH_SESSION_CHANGED_EVENT = "mw_auth_session_changed";

type CookieSession = {
  authenticated: true;
  user: { id: number; firstname: string | null };
  csrf_token: string;
};

const COOKIE_TOKEN_PREFIX = "cookie:";
let csrfToken: string | null = null;
let csrfOwner: string | null = null;
let sessionPromise: Promise<AuthUser | null> | null = null;
let csrfPromise: Promise<string> | null = null;
class LegacySessionRejected extends Error {}

export type AuthUser = {
  id: number;
  email?: string;
  firstname?: string | null;
  lastname?: string | null;
  phone?: string | null;
  is_active?: boolean;
  is_admin?: boolean;
  shipping_address?: string | null;
  shipping_city?: string | null;
  shipping_postal_code?: string | null;
  billing_address?: string | null;
  billing_city?: string | null;
  billing_postal_code?: string | null;
  CIF?: string | null;
  has_password?: boolean;
};

let profileToken: string | null = null;
let profileOwnerId: number | null = null;
let profile: CustomerProfile | null = null;
let pendingProfile: { token: string; promise: Promise<CustomerProfile> } | null = null;
let profileVersion = 0;

function clearPersonalDraft() {
  window.sessionStorage.removeItem("mw_checkout_customer_details");
}

function syncToken(token: string | null, preserveDraft = false) {
  if (profileToken !== token) {
    let nextOwnerId: number | null = null;
    try {
      const id = JSON.parse(window.localStorage.getItem(CUSTOMER_USER_STORAGE_KEY) || "null")?.id;
      if (Number.isInteger(id)) nextOwnerId = id;
    } catch { /* Invalid legacy profile is discarded by getStoredUser. */ }
    if (profileToken !== null && !preserveDraft && profileOwnerId !== nextOwnerId) clearPersonalDraft();
    profileToken = token;
    profileOwnerId = nextOwnerId;
    profile = null;
    pendingProfile = null;
    csrfToken = null;
    csrfOwner = null;
    csrfPromise = null;
    profileVersion += 1;
  }
}

function isCookieToken(token: string) {
  return token.startsWith(COOKIE_TOKEN_PREFIX);
}

async function readCookieSession(): Promise<CookieSession> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/session`, {
    credentials: "include",
    cache: "no-store"
  });
  if (!response.ok) throw new Error("La sesión mediante cookie no está disponible.");
  const session = (await response.json()) as CookieSession;
  if (!session.authenticated || !Number.isInteger(session.user?.id) || !session.csrf_token) {
    throw new Error("La respuesta de sesión no es válida.");
  }
  return session;
}

async function exchangeToken(token: string) {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/session/exchange`, {
    method: "POST",
    credentials: "include",
    headers: { Authorization: `Bearer ${token}` }
  });
  if (response.status === 401 || response.status === 403) throw new LegacySessionRejected("La sesión anterior ha caducado.");
  if (!response.ok) throw new Error("No se pudo canjear la sesión anterior.");
  return readCookieSession();
}

function rememberCookieSession(session: CookieSession, fullProfile?: CustomerProfile) {
  const previous = getStoredUser();
  if (previous?.id !== session.user.id) clearPersonalDraft();
  const marker = crypto.randomUUID();
  const token = `${COOKIE_TOKEN_PREFIX}${marker}`;
  window.localStorage.setItem(CUSTOMER_USER_STORAGE_KEY, JSON.stringify(minimalUser(session.user)));
  window.localStorage.setItem(CUSTOMER_SESSION_STORAGE_KEY, marker);
  window.localStorage.removeItem(CUSTOMER_TOKEN_STORAGE_KEY);
  syncToken(token, previous?.id === session.user.id);
  csrfToken = session.csrf_token;
  csrfOwner = token;
  profile = fullProfile ?? null;
  profileVersion += 1;
  emitAuthSessionChanged();
}

function minimalUser(user: AuthUser) {
  return { id: user.id, firstname: user.firstname ?? null };
}

function emitAuthSessionChanged() {
  if (typeof window === "undefined") {
    return;
  }

  window.dispatchEvent(new Event(AUTH_SESSION_CHANGED_EVENT));
}

export async function saveSession(user: AuthUser) {
  if (typeof window === "undefined") {
    return;
  }
  const previous = getToken();
  const session = await readCookieSession();
  const current = getToken();
  if (session.user.id !== user.id || (current !== previous && getStoredUser()?.id !== user.id)) {
    throw new Error("La sesión ha cambiado durante el acceso.");
  }
  rememberCookieSession(session, user.email ? (user as CustomerProfile) : undefined);
}

export function cacheCustomerProfile(token: string, user: CustomerProfile) {
  if (getToken() !== token) return false;
  profile = user;
  profileVersion += 1;
  window.localStorage.setItem(CUSTOMER_USER_STORAGE_KEY, JSON.stringify(minimalUser(user)));
  emitAuthSessionChanged();
  return true;
}

export function loadCustomerProfile(token: string): Promise<CustomerProfile> {
  if (getToken() !== token) return Promise.reject(new Error("La sesión ha cambiado."));
  if (profile?.email) return Promise.resolve(profile);
  if (pendingProfile?.token === token) return pendingProfile.promise;
  const version = profileVersion;
  const promise = import("@/lib/customer-profile-client")
    .then(({ fetchCustomerProfile }) => fetchCustomerProfile(token))
    .then((user) => {
      if (getToken() !== token) throw new Error("La sesión ha cambiado.");
      if (version !== profileVersion) {
        if (profile) return profile;
        throw new Error("El perfil ha cambiado.");
      }
      cacheCustomerProfile(token, user);
      return user;
    })
    .finally(() => {
      if (pendingProfile?.promise === promise) pendingProfile = null;
    });
  pendingProfile = { token, promise };
  return promise;
}

export function getToken() {
  if (typeof window === "undefined") {
    return null;
  }

  const marker = window.localStorage.getItem(CUSTOMER_SESSION_STORAGE_KEY);
  const token = marker && window.localStorage.getItem(CUSTOMER_USER_STORAGE_KEY)
    ? `${COOKIE_TOKEN_PREFIX}${marker}` : null;
  syncToken(token);
  return token;
}

export function restoreSession(): Promise<AuthUser | null> {
  if (typeof window === "undefined") return Promise.resolve(null);
  if (sessionPromise) return sessionPromise;
  const initialToken = getToken();
  const legacy = !initialToken ? window.localStorage.getItem(CUSTOMER_TOKEN_STORAGE_KEY) : null;
  const promise = (async () => {
    if (legacy) {
      try {
        const session = await exchangeToken(legacy);
        if (window.localStorage.getItem(CUSTOMER_TOKEN_STORAGE_KEY) !== legacy || getToken() !== initialToken) return null;
        const stored = getStoredUser();
        if (stored && stored.id !== session.user.id) {
          discardLegacySession();
          return null;
        }
        rememberCookieSession(session);
        return session.user;
      } catch (error) {
        if (error instanceof LegacySessionRejected && window.localStorage.getItem(CUSTOMER_TOKEN_STORAGE_KEY) === legacy) {
          discardLegacySession();
        }
        return null;
      }
    }
    try {
      const session = await readCookieSession();
      if (getToken() !== initialToken) return null;
      const stored = getStoredUser();
      if (stored && stored.id !== session.user.id) {
        clearSession();
        return null;
      }
      if (!initialToken) rememberCookieSession(session);
      else {
        csrfToken = session.csrf_token;
        csrfOwner = initialToken;
      }
      return session.user;
    } catch {
      if (initialToken && getToken() === initialToken) clearSession();
      return null;
    }
  })().finally(() => {
    if (sessionPromise === promise) sessionPromise = null;
  });
  sessionPromise = promise;
  return promise;
}

async function csrfFor(token: string) {
  if (csrfOwner === token && csrfToken) return csrfToken;
  if (csrfPromise) return csrfPromise;
  const promise = readCookieSession().then((session) => {
    if (getToken() !== token || getStoredUser()?.id !== session.user.id) {
      throw new Error("La sesión ha cambiado.");
    }
    csrfToken = session.csrf_token;
    csrfOwner = token;
    return session.csrf_token;
  }).finally(() => {
    if (csrfPromise === promise) csrfPromise = null;
  });
  csrfPromise = promise;
  return promise;
}

export async function authenticatedFetch(
  url: string,
  token: string,
  init: RequestInit = {},
  fetcher: typeof fetch = fetch
) {
  if (!token || (typeof window !== "undefined" && getToken() !== token)) throw new Error("La sesión ha cambiado.");
  const headers = new Headers(init.headers);
  if (!isCookieToken(token)) throw new Error("Se requiere una sesión mediante cookie.");
  headers.delete("Authorization");
  const method = (init.method || "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    headers.set("X-CSRF-TOKEN", await csrfFor(token));
  }
  const response = await fetcher(url, { ...init, headers, credentials: "include" });
  if (typeof window !== "undefined" && getToken() !== token) throw new Error("La sesión ha cambiado.");
  if (response.status === 401) clearSession();
  return response;
}

export async function logoutSession() {
  const token = getToken();
  if (token && isCookieToken(token)) {
    const response = await fetch(`${getApiBaseUrl()}/api/auth/session/logout`, {
      method: "POST",
      credentials: "include",
      headers: { "X-CSRF-TOKEN": await csrfFor(token) }
    });
    if (!response.ok && response.status !== 401) throw new Error("No se pudo cerrar la sesión.");
  }
  if (getToken() === token) clearSession();
}

export function getStoredUser(): AuthUser | null {
  if (typeof window === "undefined") {
    return null;
  }

  const rawUser = window.localStorage.getItem(CUSTOMER_USER_STORAGE_KEY);
  if (!rawUser || rawUser === "undefined") {
    return null;
  }

  try {
    const parsed = JSON.parse(rawUser) as unknown;
    if (!parsed || typeof parsed !== "object") return null;
    const user = parsed as AuthUser;
    if (!Number.isInteger(user.id) || user.id <= 0) return null;
    const minimal = minimalUser(user);
    if (rawUser !== JSON.stringify(minimal)) {
      window.localStorage.setItem(CUSTOMER_USER_STORAGE_KEY, JSON.stringify(minimal));
    }
    return profileToken === getToken() && profile?.id === user.id ? profile : minimal;
  } catch {
    clearSession();
    return null;
  }
}

export function clearSession() {
  if (typeof window === "undefined") {
    return;
  }

  window.localStorage.removeItem(CUSTOMER_TOKEN_STORAGE_KEY);
  window.localStorage.removeItem(CUSTOMER_SESSION_STORAGE_KEY);
  window.localStorage.removeItem(CUSTOMER_USER_STORAGE_KEY);
  syncToken(null);
  clearPersonalDraft();
  emitAuthSessionChanged();
}

function discardLegacySession() {
  window.localStorage.removeItem(CUSTOMER_TOKEN_STORAGE_KEY);
  window.localStorage.removeItem(CUSTOMER_SESSION_STORAGE_KEY);
  window.localStorage.removeItem(CUSTOMER_USER_STORAGE_KEY);
  syncToken(null, true);
  emitAuthSessionChanged();
}

export function clearPersonalCheckoutDraft() {
  if (typeof window !== "undefined") clearPersonalDraft();
}

export function subscribeToAuthSessionChanges(listener: () => void) {
  if (typeof window === "undefined") {
    return () => {};
  }

  window.addEventListener(AUTH_SESSION_CHANGED_EVENT, listener);

  return () => {
    window.removeEventListener(AUTH_SESSION_CHANGED_EVENT, listener);
  };
}

export function getSafeInternalPath(value: string | null | undefined) {
  const trimmed = value?.trim();
  if (!trimmed || !trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.includes("\\")) {
    return "/";
  }

  try {
    const parsed = new URL(trimmed, window.location.origin);
    return parsed.origin === window.location.origin
      ? `${parsed.pathname}${parsed.search}${parsed.hash}`
      : "/";
  } catch {
    return "/";
  }
}
