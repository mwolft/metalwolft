import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { assistantSettings, buildAssistantWhatsAppUrl, getAssistantRoute, isWithinAttentionHours } from "./whatsapp-assistant.ts";

test("Madrid attention hours respect weekdays and daylight saving time", () => {
  assert.equal(isWithinAttentionHours(new Date("2026-01-05T06:59:00Z")), false);
  assert.equal(isWithinAttentionHours(new Date("2026-01-05T07:00:00Z")), true);
  assert.equal(isWithinAttentionHours(new Date("2026-01-05T18:00:00Z")), false);
  assert.equal(isWithinAttentionHours(new Date("2026-07-06T05:59:00Z")), false);
  assert.equal(isWithinAttentionHours(new Date("2026-07-06T06:00:00Z")), true);
  assert.equal(isWithinAttentionHours(new Date("2026-07-06T17:00:00Z")), false);
  assert.equal(isWithinAttentionHours(new Date("2026-07-04T10:00:00Z")), false);
});

test("contextual invitations use actual routes and configurator interaction", () => {
  const cases = [
    ["/", "inicio", "¿Necesitas ayuda con tus rejas?"],
    ["/rejas-para-ventanas", "catalogo", "¿No sabes qué modelo elegir?"],
    ["/rejas-para-ventanas/abatibles", "catalogo", "¿No sabes qué modelo elegir?"],
    ["/rejas-para-ventanas-modernas", "catalogo", "¿No sabes qué modelo elegir?"],
    ["/rejas-para-ventanas/reja-fija-albany", "producto", "¿Tienes dudas sobre esta reja?"],
    ["/instalation-rejas-para-ventanas", "instalacion", "¿Tienes dudas sobre el montaje?"],
    ["/cart", "carrito", "¿Alguna duda antes de realizar tu pedido?"],
    ["/contact", "otras", "¿Necesitas ayuda?"]
  ];
  for (const [path, context, invitation] of cases) {
    assert.deepEqual(getAssistantRoute(path), { enabled: true, context, invitation });
  }
  assert.deepEqual(getAssistantRoute("/rejas-para-ventanas/reja-fija-albany", true), {
    enabled: true, context: "configurador", invitation: "¿Necesitas ayuda con las medidas?"
  });
  for (const path of ["/checkout", "/checkout/payment", "/mi-cuenta/pedidos", "/admin", "/diseno-previo/checkout", "/thank-you"]) {
    assert.equal(getAssistantRoute(path).enabled, false);
  }
});

test("invitation timing, once-per-session guard and consent-aware events stay wired", async () => {
  assert.equal(assistantSettings.INVITATION_DELAY_MS, 15_000);
  assert.equal(assistantSettings.INVITATION_DURATION_MS, 10_000);
  const source = await readFile(new URL("../components/layout/WhatsAppAssistant.tsx", import.meta.url), "utf8");
  assert.match(source, /performance\.now\(\) - started/);
  assert.match(source, /setTimeout\([\s\S]*?remainingRef\.current\)/);
  assert.match(source, /sessionStorage\.getItem\(assistantSettings\.invitationSessionKey\)/);
  assert.match(source, /sessionStorage\.setItem\(assistantSettings\.invitationSessionKey/);
  assert.match(source, /visibilitychange/);
  assert.match(source, /\.mw-cookie-consent/);
  assert.match(source, /pushGtmEvent\(\{ event: "whatsapp_invitation_impression"/);
  assert.match(source, /pushGtmEvent\(\{ event: "whatsapp_invitation_click"/);
  assert.match(source, /pushGtmEvent\(\{ event: "whatsapp_invitation_dismiss"/);
  assert.match(source, /useEffect\(\(\) => \{[\s\S]*?reevaluateRef\.current = onActivity;[\s\S]*?\}, \[\]\);/);
});

test("WhatsApp message replaces the centralized default without duplicate query parameters", () => {
  const url = new URL(buildAssistantWhatsAppUrl("https://wa.me/34634112604?text=Anterior", " ¿Cuánto cuesta? "));
  assert.equal(url.pathname, "/34634112604");
  assert.deepEqual(url.searchParams.getAll("text"), ["¿Cuánto cuesta?"]);
});
