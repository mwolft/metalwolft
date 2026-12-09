"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CONSENT_SETTINGS_OPEN_EVENT, getConsentPreferences, setConsentPreferences } from "@/lib/analytics";

export function CookieConsentBanner() {
  const [isReady, setIsReady] = useState(false);
  const [isOpen, setIsOpen] = useState(false);
  const [showPreferences, setShowPreferences] = useState(false);
  const [analytics, setAnalytics] = useState(false);
  const [advertising, setAdvertising] = useState(false);

  useEffect(() => {
    setIsOpen(getConsentPreferences() === null);
    setIsReady(true);
    const openSettings = () => {
      const current = getConsentPreferences();
      setAnalytics(current?.analytics ?? false);
      setAdvertising(current?.advertising ?? false);
      setShowPreferences(true);
      setIsOpen(true);
    };
    window.addEventListener(CONSENT_SETTINGS_OPEN_EVENT, openSettings);
    return () => window.removeEventListener(CONSENT_SETTINGS_OPEN_EVENT, openSettings);
  }, []);

  if (!isReady || !isOpen) return null;
  function saveConsent(nextAnalytics: boolean, nextAdvertising: boolean) {
    const wasAnalyticsEnabled = getConsentPreferences()?.analytics === true;
    if (setConsentPreferences({ analytics: nextAnalytics, advertising: nextAdvertising })) {
      setIsOpen(false);
      setShowPreferences(false);
      // GTM cannot be unloaded once initialized. Reload to stop its existing listeners after revocation.
      if (wasAnalyticsEnabled && !nextAnalytics) window.location.reload();
    }
  }

  return (
    <section aria-labelledby="mw-cookie-consent-title" className="mw-cookie-consent" role="region">
      <div className="mw-cookie-consent__content">
        <div className="mw-cookie-consent__copy">
          <p id="mw-cookie-consent-title">
            Utilizamos cookies necesarias para el funcionamiento de la web. Con tu permiso, usamos cookies analíticas para mejorarla y publicitarias para medir y personalizar nuestros anuncios.{" "}
            <Link href="/politica-cookies">Política de cookies</Link>
          </p>
          {showPreferences && (
            <div className="mw-cookie-consent__preferences" role="group" aria-label="Preferencias de cookies">
              <span>Necesarias <small>Siempre activas</small></span>
              <label><input type="checkbox" checked={analytics} onChange={(event) => setAnalytics(event.target.checked)} /> Analíticas</label>
              <label><input type="checkbox" checked={advertising} onChange={(event) => setAdvertising(event.target.checked)} /> Publicitarias</label>
            </div>
          )}
        </div>
        <div className="mw-cookie-consent__actions">
          <button className="mw-button mw-button--primary" onClick={() => saveConsent(true, true)} type="button">Aceptar todas</button>
          <button className="mw-button mw-button--primary" onClick={() => saveConsent(false, false)} type="button">Solo necesarias</button>
          {showPreferences ? (
            <button className="mw-button mw-button--secondary" onClick={() => saveConsent(analytics, advertising)} type="button">Guardar selección</button>
          ) : (
            <button className="mw-button mw-button--secondary" onClick={() => setShowPreferences(true)} type="button">Configurar preferencias</button>
          )}
        </div>
      </div>
    </section>
  );
}
