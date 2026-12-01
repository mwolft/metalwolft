import assert from "node:assert/strict";
import test from "node:test";
import { buildAssistantWhatsAppUrl, getAssistantRoute, isWithinAttentionHours } from "./whatsapp-assistant.ts";

test("Madrid attention hours respect weekdays and daylight saving time", () => {
  assert.equal(isWithinAttentionHours(new Date("2026-01-05T06:59:00Z")), false);
  assert.equal(isWithinAttentionHours(new Date("2026-01-05T07:00:00Z")), true);
  assert.equal(isWithinAttentionHours(new Date("2026-01-05T18:00:00Z")), false);
  assert.equal(isWithinAttentionHours(new Date("2026-07-06T05:59:00Z")), false);
  assert.equal(isWithinAttentionHours(new Date("2026-07-06T06:00:00Z")), true);
  assert.equal(isWithinAttentionHours(new Date("2026-07-06T17:00:00Z")), false);
  assert.equal(isWithinAttentionHours(new Date("2026-07-04T10:00:00Z")), false);
});

test("route invitations and sensitive exclusions", () => {
  assert.match(getAssistantRoute("/").invitation, /reja de seguridad/);
  assert.match(getAssistantRoute("/rejas-para-ventanas").invitation, /elegir/);
  assert.match(getAssistantRoute("/rejas-para-ventanas/abatibles").invitation, /apertura/);
  assert.match(getAssistantRoute("/rejas-para-ventanas/albany").invitation, /medidas/);
  assert.match(getAssistantRoute("/instalation-rejas-para-ventanas").invitation, /instalar/);
  assert.equal(getAssistantRoute("/cart").invitation, null);
  for (const path of ["/checkout", "/mi-cuenta/pedidos", "/admin", "/diseno-previo/checkout", "/thank-you"]) {
    assert.equal(getAssistantRoute(path).enabled, false);
  }
});

test("WhatsApp message replaces the centralized default without duplicate query parameters", () => {
  const url = new URL(buildAssistantWhatsAppUrl("https://wa.me/34634112604?text=Anterior", " ¿Cuánto cuesta? "));
  assert.equal(url.pathname, "/34634112604");
  assert.deepEqual(url.searchParams.getAll("text"), ["¿Cuánto cuesta?"]);
});
