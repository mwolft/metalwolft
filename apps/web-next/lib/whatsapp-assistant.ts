export const assistantSettings = {
  timeZone: "Europe/Madrid",
  openingHour: 8,
  closingHour: 19,
  INVITATION_DELAY_MS: 15_000,
  INVITATION_DURATION_MS: 10_000,
  invitationSessionKey: "mw_whatsapp_invitation_v1"
} as const;

export type AssistantContext = "inicio" | "catalogo" | "producto" | "configurador" | "instalacion" | "carrito" | "otras";
export type AssistantRoute = { enabled: boolean; invitation: string; context: AssistantContext };

export function getAssistantRoute(pathname: string, configuratorInteracted = false): AssistantRoute {
  if (
    /^\/(checkout|mi-cuenta|admin|login|registro|reset-password|forgot-password)(\/|$)/.test(pathname) ||
    /^\/diseno-previo\/(checkout|confirmado)(\/|$)/.test(pathname) ||
    pathname === "/thank-you"
  ) return { enabled: false, invitation: "", context: "otras" };
  if (pathname === "/") return { enabled: true, invitation: "¿Necesitas ayuda con tus rejas?", context: "inicio" };
  if (pathname === "/cart") return { enabled: true, invitation: "¿Alguna duda antes de realizar tu pedido?", context: "carrito" };
  if (pathname === "/instalation-rejas-para-ventanas") {
    return { enabled: true, invitation: "¿Tienes dudas sobre el montaje?", context: "instalacion" };
  }
  if (["/rejas-para-ventanas", "/rejas-para-ventanas/abatibles", "/rejas-para-ventanas-modernas", "/rejas-para-ventanas-sin-obra"].includes(pathname)) {
    return { enabled: true, invitation: "¿No sabes qué modelo elegir?", context: "catalogo" };
  }
  if (/^\/rejas-para-ventanas\/[^/]+$/.test(pathname)) {
    if (configuratorInteracted) return { enabled: true, invitation: "¿Necesitas ayuda con las medidas?", context: "configurador" };
    return { enabled: true, invitation: "¿Tienes dudas sobre esta reja?", context: "producto" };
  }
  return { enabled: true, invitation: "¿Necesitas ayuda?", context: "otras" };
}

export function isWithinAttentionHours(date: Date): boolean {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: assistantSettings.timeZone,
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23"
  }).formatToParts(date);
  const values = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  const minuteOfDay = Number(values.hour) * 60 + Number(values.minute);
  return !["Sat", "Sun"].includes(values.weekday) &&
    minuteOfDay >= assistantSettings.openingHour * 60 &&
    minuteOfDay < assistantSettings.closingHour * 60;
}

export function buildAssistantWhatsAppUrl(baseUrl: string, message: string): string {
  const url = new URL(baseUrl);
  url.searchParams.set("text", message.trim());
  return url.toString();
}

export const ASSISTANT_SWIPE_CLOSE_THRESHOLD_PX = 72;

export function assistantSwipeOffset(deltaY: number) {
  return Math.sign(deltaY) * Math.min(Math.abs(deltaY) * 0.35, 32);
}

export function shouldCloseAssistantSwipe(deltaY: number) {
  return Math.abs(deltaY) >= ASSISTANT_SWIPE_CLOSE_THRESHOLD_PX;
}
