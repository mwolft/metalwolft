import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { ASSISTANT_SWIPE_CLOSE_THRESHOLD_PX, assistantSettings, buildAssistantWhatsAppUrl, getAssistantRoute, isWithinAttentionHours, shouldCloseAssistantSwipe } from "./whatsapp-assistant.ts";
import { whatsappAvatarDataUrl } from "./whatsapp-avatar-data.ts";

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

test("panel and invitation motion keep close mounted, reversible and reduced-motion safe", async () => {
  const source = await readFile(new URL("../components/layout/WhatsAppAssistant.tsx", import.meta.url), "utf8");
  const styles = await readFile(new URL("../app/globals.css", import.meta.url), "utf8");
  assert.match(source, /const PANEL_CLOSE_MS = 430/);
  assert.match(source, /const INVITATION_EXIT_MS = 220/);
  assert.match(source, /window\.clearTimeout\(panelCloseTimerRef\.current\)/);
  assert.match(source, /onAnimationEnd=\{\(event\) => \{ if \(event\.target === event\.currentTarget && panelPhaseRef\.current === "entering"\)/);
  assert.match(source, /panelPhaseRef\.current === "closing"\) \{[\s\S]*?setPanelPhase\(null\)/);
  assert.match(source, /aria-hidden=\{panelPhase === "closing"\} inert=\{panelPhase === "closing"\}/);
  assert.match(styles, /\.mw-wa-panel\.is-entering \{ animation: mw-wa-panel-unfold 620ms/);
  assert.match(styles, /\.mw-wa-panel\.is-closing \{ animation: mw-wa-panel-fold 430ms[^}]*pointer-events: none/);
  assert.match(styles, /55% \{ opacity: 1; transform: perspective\(850px\) rotateX\(22deg\) scaleY\(\.72\)/);
  assert.match(styles, /83% \{ opacity: 1; transform: perspective\(850px\) rotateX\(-8deg\) scaleY\(\.96\)/);
  assert.match(styles, /\.mw-wa-invitation\.is-leaving \{ animation: mw-wa-invitation-fold-out 220ms[^}]*pointer-events: none/);
  assert.match(styles, /@keyframes mw-wa-invitation-fold-in/);
  assert.match(styles, /\.mw-wa-panel \{ transform-origin: center bottom; \}/);
  assert.match(styles, /@media \(hover: hover\) and \(pointer: fine\)/);
  assert.match(styles, /@media \(prefers-reduced-motion: reduce\)/);
});

test("avatar uses the original WebP inline and decodes before the panel opens", async () => {
  const source = await readFile(new URL("../components/layout/WhatsAppAssistant.tsx", import.meta.url), "utf8");
  const original = await readFile(new URL("../public/images/whatsapp-avatar.webp", import.meta.url));
  assert.equal(whatsappAvatarDataUrl, `data:image/webp;base64,${original.toString("base64")}`);
  assert.match(source, /if \(!route\.enabled\) return;\s*const avatar = new window\.Image\(\);\s*avatar\.src = whatsappAvatarDataUrl;\s*void avatar\.decode\(\)/);
  assert.match(source, /<Image className="mw-wa-avatar" src=\{whatsappAvatarDataUrl\}[^>]*loading="eager" unoptimized/);
});

test("contextual invitation reuses the inline avatar without crowding its copy", async () => {
  const source = await readFile(new URL("../components/layout/WhatsAppAssistant.tsx", import.meta.url), "utf8");
  const styles = await readFile(new URL("../app/globals.css", import.meta.url), "utf8");
  assert.match(source, /<Image className="mw-wa-invitation__avatar" src=\{whatsappAvatarDataUrl\} alt="" width=\{42\} height=\{42\} loading="eager" unoptimized/);
  assert.match(source, /mw-wa-invitation__copy"><strong>\{route\.invitation\}<\/strong><span>Habla con tu fabricante<\/span>/);
  assert.match(styles, /\.mw-wa-invitation__open \{ display: flex; flex: 1; align-items: center;[^}]*min-width: 0/);
  assert.match(styles, /\.mw-wa-invitation__avatar \{ flex: none; width: 2\.625rem; height: 2\.625rem; border-radius: 50%/);
  assert.match(styles, /\.mw-wa-invitation__copy \{ min-width: 0; \}/);
});

test("mobile content swipe closes only for an intentional vertical gesture", async () => {
  assert.equal(ASSISTANT_SWIPE_CLOSE_THRESHOLD_PX, 72);
  for (const delta of [-71, -1, 0, 1, 71]) assert.equal(shouldCloseAssistantSwipe(0, delta), false);
  for (const delta of [-72, 72, -140, 140]) assert.equal(shouldCloseAssistantSwipe(0, delta), true);
  assert.equal(shouldCloseAssistantSwipe(60, 72), false);
  assert.equal(shouldCloseAssistantSwipe(40, 72), true);
  assert.equal(shouldCloseAssistantSwipe(120, 80), false);

  const source = await readFile(new URL("../components/layout/WhatsAppAssistant.tsx", import.meta.url), "utf8");
  const styles = await readFile(new URL("../app/globals.css", import.meta.url), "utf8");
  assert.match(source, /onTouchStart=\{onPanelTouchStart\} onTouchMove=\{onPanelTouchMove\} onTouchEnd=\{onPanelTouchEnd\} onTouchCancel=\{onPanelTouchCancel\}/);
  assert.match(source, /event\.touches\.length !== 1 \|\| keyboardVisible/);
  assert.match(source, /event\.target\.closest\("button, a, input, textarea, select, label, \[contenteditable\], \[role='button'\]"\)/);
  assert.match(source, /body\?\.contains\(event\.target\) && body\.scrollHeight > body\.clientHeight \+ 1/);
  assert.match(source, /window\.getSelection\(\)\?\.toString\(\)/);
  assert.match(source, /window\.scrollY !== swipe\.scrollY/);
  assert.match(source, /if \(event\.touches\.length !== 1\) swipeRef\.current = null/);
  assert.match(source, /function onPanelTouchCancel\(\) \{\s*swipeRef\.current = null/);
  assert.match(source, /shouldCloseAssistantSwipe\(touch\.clientX - swipe\.startX, touch\.clientY - swipe\.startY\)\) closePanel\(\)/);
  assert.match(source, /panel\.addEventListener\("touchmove", preventDocumentScroll, \{ passive: false \}\)/);
  assert.match(source, /return \(\) => panel\.removeEventListener\("touchmove", preventDocumentScroll\)/);
  assert.match(source, /!swipe \|\| event\.touches\.length !== 1 \|\| event\.touches\[0\]\.identifier !== swipe\.identifier/);
  assert.match(source, /if \(event\.cancelable\) event\.preventDefault\(\)/);
  assert.match(styles, /\.mw-wa-panel__body, \.mw-wa-message textarea \{ overscroll-behavior: contain; \}/);
  assert.doesNotMatch(source, /dragOffset|setPointerCapture|onHeaderPointerDown/);
  assert.doesNotMatch(styles, /mw-wa-drag-y|mw-wa-panel__header::before/);
  assert.match(styles, /@media \(prefers-reduced-motion: reduce\)/);
});

test("WhatsApp message replaces the centralized default without duplicate query parameters", () => {
  const url = new URL(buildAssistantWhatsAppUrl("https://wa.me/34634112604?text=Anterior", " ¿Cuánto cuesta? "));
  assert.equal(url.pathname, "/34634112604");
  assert.deepEqual(url.searchParams.getAll("text"), ["¿Cuánto cuesta?"]);
});
