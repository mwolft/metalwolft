"use client";

import Script from "next/script";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import {
  ANALYTICS_CONSENT_CHANGED_EVENT,
  applyGoogleConsentMode,
  getConsentPreferences,
  hasAnalyticsConsent
} from "@/lib/analytics";

const gtmId = process.env.NEXT_PUBLIC_GTM_ID?.trim() || "GTM-P5Z39HKV";

export function GtmAnalytics() {
  const pathname = usePathname();
  const [isEnabled, setIsEnabled] = useState(false);

  useEffect(() => {
    const updateConsent = () => {
      const hasConsent = hasAnalyticsConsent();

      // Establish denied defaults before GTM can load, including on return visits.
      applyGoogleConsentMode(getConsentPreferences());

      setIsEnabled(hasConsent);
    };

    updateConsent();
    window.addEventListener(ANALYTICS_CONSENT_CHANGED_EVENT, updateConsent);

    return () => {
      window.removeEventListener(ANALYTICS_CONSENT_CHANGED_EVENT, updateConsent);
    };
  }, []);

  if (!isEnabled || !gtmId || pathname === "/fotos-clientes") {
    return null;
  }

  return (
    <Script
      id="mw-gtm-bootstrap"
      src="/scripts/gtm-bootstrap.js"
      strategy="afterInteractive"
      data-gtm-id={gtmId}
    />
  );
}
