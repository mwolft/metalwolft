export const assistantSettings = {
  timeZone: "Europe/Madrid",
  openingHour: 8,
  closingHour: 19,
  invitationDelayMs: 20_000,
  invitationDurationMs: 8_000,
  invitationSessionKey: "mw_whatsapp_invitation_v1"
} as const;

export type AssistantRoute = { enabled: boolean; invitation: string | null };

export function getAssistantRoute(pathname: string): AssistantRoute {
  if (
    /^\/(checkout|mi-cuenta|admin|login|registro|reset-password|forgot-password)(\/|$)/.test(pathname) ||
    /^\/diseno-previo\/(checkout|confirmado)(\/|$)/.test(pathname) ||
    pathname === "/thank-you"
  ) return { enabled: false, invitation: null };
  if (pathname === "/cart") return { enabled: true, invitation: null };
  if (pathname === "/") return { enabled: true, invitation: "¿Buscas una reja de seguridad a medida?" };
  if (pathname === "/rejas-para-ventanas/abatibles") return { enabled: true, invitation: "¿Tienes dudas sobre el sistema de apertura?" };
  if (pathname === "/rejas-para-ventanas") return { enabled: true, invitation: "¿Necesitas ayuda para elegir tu reja?" };
  if (pathname === "/instalation-rejas-para-ventanas" || pathname === "/medir-hueco-rejas-para-ventanas") {
    return { enabled: true, invitation: "¿Tienes dudas sobre cómo instalar tu reja?" };
  }
  if (/^\/rejas-para-ventanas\/[^/]+$/.test(pathname)) {
    return { enabled: true, invitation: "¿Necesitas ayuda con las medidas de este modelo?" };
  }
  return { enabled: true, invitation: null };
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
