import type { CustomerProfile } from "@/lib/customer-profile-client";

export const CUSTOMER_TOKEN_STORAGE_KEY = "mw_customer_token";
export const CUSTOMER_USER_STORAGE_KEY = "mw_customer_user";
export const AUTH_SESSION_CHANGED_EVENT = "mw_auth_session_changed";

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
let profile: CustomerProfile | null = null;
let pendingProfile: { token: string; promise: Promise<CustomerProfile> } | null = null;
let profileVersion = 0;

function clearPersonalDraft() {
  window.sessionStorage.removeItem("mw_checkout_customer_details");
}

function syncToken(token: string | null) {
  if (profileToken !== token) {
    if (profileToken !== null) clearPersonalDraft();
    profileToken = token;
    profile = null;
    pendingProfile = null;
    profileVersion += 1;
  }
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

export function saveSession(accessToken: string, user: AuthUser) {
  if (typeof window === "undefined") {
    return;
  }

  if (window.localStorage.getItem(CUSTOMER_TOKEN_STORAGE_KEY) !== accessToken) {
    clearPersonalDraft();
  }
  syncToken(accessToken);
  profile = user.email ? (user as CustomerProfile) : null;
  profileVersion += 1;
  window.localStorage.setItem(CUSTOMER_TOKEN_STORAGE_KEY, accessToken);
  window.localStorage.setItem(CUSTOMER_USER_STORAGE_KEY, JSON.stringify(minimalUser(user)));
  emitAuthSessionChanged();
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

  const token = window.localStorage.getItem(CUSTOMER_TOKEN_STORAGE_KEY);
  syncToken(token);
  return token;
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
  window.localStorage.removeItem(CUSTOMER_USER_STORAGE_KEY);
  syncToken(null);
  clearPersonalDraft();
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
