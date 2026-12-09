"use client";

import { CONSENT_SETTINGS_OPEN_EVENT } from "@/lib/analytics";

export function CookieConsentSettingsButton() {
  return (
    <button
      className="mw-footer__cookie-settings"
      onClick={() => window.dispatchEvent(new Event(CONSENT_SETTINGS_OPEN_EVENT))}
      type="button"
    >
      Configurar cookies
    </button>
  );
}
