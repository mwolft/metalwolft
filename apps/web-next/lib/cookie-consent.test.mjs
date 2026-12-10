import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const [analytics, banner, gtm, footer, settings, styles] = await Promise.all([
  readFile(new URL("./analytics.ts", import.meta.url), "utf8"),
  readFile(new URL("../components/analytics/CookieConsentBanner.tsx", import.meta.url), "utf8"),
  readFile(new URL("../components/analytics/GtmAnalytics.tsx", import.meta.url), "utf8"),
  readFile(new URL("../components/layout/SiteFooter.tsx", import.meta.url), "utf8"),
  readFile(new URL("../components/analytics/CookieConsentSettingsButton.tsx", import.meta.url), "utf8"),
  readFile(new URL("../app/globals.css", import.meta.url), "utf8")
]);

assert.match(analytics, /mw:consent:v2/);
assert.match(analytics, /legacy === "necessary" \|\| legacy === "essential"/);
assert.doesNotMatch(analytics, /legacy === "all"\) return/);
assert.match(analytics, /analytics_storage: analytics/);
assert.match(analytics, /ad_storage: advertising/);
assert.match(analytics, /ad_user_data: advertising/);
assert.match(analytics, /ad_personalization: advertising/);
assert.match(analytics, /"consent", "default", googleConsentSettings\(null\)/);
assert.match(analytics, /"consent", "update", googleConsentSettings\(consent\)/);
assert.match(analytics, /if \(typeof window === "undefined" \|\| !hasAnalyticsConsent\(\)\) return false/);
assert.match(banner, /getConsentPreferences\(\) === null/);
assert.match(banner, /href="\/politica-cookies"/);
assert.match(banner, /role="switch" checked=\{analytics\}/);
assert.match(banner, /role="switch" checked=\{advertising\}/);
assert.match(banner, /aria-labelledby="mw-cookie-preferences-title"/);
assert.match(styles, /\.mw-cookie-consent__preference input:focus-visible \+ \.mw-cookie-consent__switch/);
assert.match(styles, /\.mw-cookie-consent__actions \.mw-button--primary/);
for (const label of ["Aceptar todas", "Solo necesarias", "Configurar preferencias", "Guardar selección", "Necesarias", "Analíticas", "Publicitarias"]) assert.ok(banner.includes(label));
assert.match(banner, /saveConsent\(true, true\)/);
assert.match(banner, /saveConsent\(false, false\)/);
assert.match(banner, /saveConsent\(analytics, advertising\)/);
assert.match(banner, /wasAnalyticsEnabled && !nextAnalytics/);
assert.match(banner, /window\.location\.reload\(\)/);
assert.match(gtm, /applyGoogleConsentMode\(getConsentPreferences\(\)\)/);
assert.match(gtm, /setIsEnabled\(hasConsent\)/);
assert.ok(gtm.indexOf("applyGoogleConsentMode(getConsentPreferences())") < gtm.indexOf("setIsEnabled(hasConsent)"));
assert.match(gtm, /if \(!isEnabled \|\| !gtmId/);
assert.match(footer, /<CookieConsentSettingsButton \/>/);
assert.match(settings, /CONSENT_SETTINGS_OPEN_EVENT/);
assert.match(styles, /\.mw-cookie-consent__preferences/);
console.log("Consent UI and wiring assertions passed");
