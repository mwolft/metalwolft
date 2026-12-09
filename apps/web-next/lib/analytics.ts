export const ANALYTICS_CONSENT_STORAGE_KEY = "mw:consent:v2";
export const ANALYTICS_CONSENT_CHANGED_EVENT = "mw:analytics-consent-changed";
export const CONSENT_SETTINGS_OPEN_EVENT = "mw:open-consent-settings";
const LEGACY_CONSENT_STORAGE_KEY = "cookiesConsent";

export type ConsentPreferences = { version: 2; analytics: boolean; advertising: boolean };
type GtmEvent = { event: string; [key: string]: unknown };
type GoogleConsentStorage = "granted" | "denied";

declare global {
  interface Window {
    dataLayer?: Array<GtmEvent | IArguments>;
    gtag?: (...args: unknown[]) => void;
    __mwGoogleConsentDefaultSet?: boolean;
  }
}

function googleConsentSettings(consent: ConsentPreferences | null) {
  const analytics: GoogleConsentStorage = consent?.analytics ? "granted" : "denied";
  const advertising: GoogleConsentStorage = consent?.advertising ? "granted" : "denied";
  return { analytics_storage: analytics, ad_storage: advertising, ad_user_data: advertising, ad_personalization: advertising };
}

function ensureGoogleTagFunction() {
  window.dataLayer = window.dataLayer || [];
  if (!window.gtag) {
    window.gtag = function gtag(..._args: unknown[]) { window.dataLayer?.push(arguments); };
  }
}

export function applyGoogleConsentMode(consent: ConsentPreferences | null) {
  if (typeof window === "undefined") return;
  ensureGoogleTagFunction();
  if (!window.__mwGoogleConsentDefaultSet) {
    window.gtag?.("consent", "default", googleConsentSettings(null));
    window.__mwGoogleConsentDefaultSet = true;
  }
  window.gtag?.("consent", "update", googleConsentSettings(consent));
}

export function getConsentPreferences(): ConsentPreferences | null {
  if (typeof window === "undefined") return null;
  try {
    let stored: unknown = null;
    try { stored = JSON.parse(window.localStorage.getItem(ANALYTICS_CONSENT_STORAGE_KEY) || "null"); } catch { /* Treat malformed preferences as absent. */ }
    if (typeof stored !== "object" || stored === null) stored = null;
    const candidate = stored as Partial<ConsentPreferences> | null;
    if (candidate?.version === 2 && typeof candidate.analytics === "boolean" && typeof candidate.advertising === "boolean") {
      return { version: 2, analytics: candidate.analytics, advertising: candidate.advertising };
    }
    // The old "all" choice covered analytics only; it cannot authorize advertising.
    const legacy = window.localStorage.getItem(LEGACY_CONSENT_STORAGE_KEY);
    if (legacy === "necessary" || legacy === "essential") return { version: 2, analytics: false, advertising: false };
  } catch { /* Unavailable storage never grants consent. */ }
  return null;
}

export function hasAnalyticsConsent() { return getConsentPreferences()?.analytics === true; }

export function setConsentPreferences(preferences: Pick<ConsentPreferences, "analytics" | "advertising">) {
  if (typeof window === "undefined") return false;
  const consent: ConsentPreferences = { version: 2, ...preferences };
  try {
    window.localStorage.setItem(ANALYTICS_CONSENT_STORAGE_KEY, JSON.stringify(consent));
  } catch {
    applyGoogleConsentMode(null);
    return false;
  }
  try { window.localStorage.removeItem(LEGACY_CONSENT_STORAGE_KEY); } catch { /* V2 remains authoritative. */ }
  applyGoogleConsentMode(consent);
  window.dispatchEvent(new Event(ANALYTICS_CONSENT_CHANGED_EVENT));
  return true;
}

export function pushGtmEvent(event: GtmEvent) {
  if (typeof window === "undefined" || !hasAnalyticsConsent()) return false;
  window.dataLayer = window.dataLayer || [];
  window.dataLayer.push(event);
  return true;
}
