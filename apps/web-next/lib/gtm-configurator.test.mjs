import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const [layout, analytics, gtm, bootstrap, configurator] = await Promise.all([
  readFile(new URL("../app/layout.tsx", import.meta.url), "utf8"),
  readFile(new URL("./analytics.ts", import.meta.url), "utf8"),
  readFile(new URL("../components/analytics/GtmAnalytics.tsx", import.meta.url), "utf8"),
  readFile(new URL("../public/scripts/gtm-bootstrap.js", import.meta.url), "utf8"),
  readFile(new URL("../components/product/ProductConfigurator.tsx", import.meta.url), "utf8")
]);
assert.match(layout, /<GtmAnalytics \/>/);
assert.match(analytics, /ANALYTICS_CONSENT_STORAGE_KEY = "mw:consent:v2"/);
assert.match(analytics, /window\.gtag = function gtag/);
assert.match(analytics, /window\.dataLayer\?\.push\(arguments\)/);
assert.match(analytics, /"consent", "default", googleConsentSettings\(null\)/);
assert.match(analytics, /"consent", "update", googleConsentSettings\(consent\)/);
assert.doesNotMatch(analytics, /event: "consent_update"/);
assert.match(gtm, /NEXT_PUBLIC_GTM_ID.*GTM-P5Z39HKV/);
assert.match(gtm, /src="\/scripts\/gtm-bootstrap\.js"/);
assert.match(gtm, /data-gtm-id=\{gtmId\}/);
assert.match(gtm, /if \(!isEnabled \|\| !gtmId/);
assert.doesNotMatch(gtm, /googletagmanager\.com\/gtm\.js/);
assert.match(bootstrap, /window\.__mwGtmBootstrapLoaded/);
assert.match(bootstrap, /https:\/\/www\.googletagmanager\.com\/gtm\.js\?id=/);
assert.match(configurator, /pushGtmEvent\(\{[\s\S]*?event: "calcular_precio"/);
assert.match(configurator, /lastTrackedQuoteKey/);
assert.doesNotMatch(configurator, /event: "purchase"/);
console.log("GTM configurator wiring assertions passed");
