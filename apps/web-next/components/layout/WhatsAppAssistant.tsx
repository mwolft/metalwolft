"use client";

import { usePathname } from "next/navigation";
import Image from "next/image";
import type { CSSProperties } from "react";
import { useEffect, useRef, useState } from "react";
import { assistantSettings, buildAssistantWhatsAppUrl, getAssistantRoute, isWithinAttentionHours } from "@/lib/whatsapp-assistant";
import { contactLinks } from "@/lib/contact";

const topics = [
  ["Tomar medidas", "Hola, necesito ayuda para tomar las medidas de mi reja."],
  ["Elegir mi reja", "Hola, necesito ayuda para elegir el modelo de reja adecuado."],
  ["Instalación", "Hola, tengo una duda sobre la instalación de una reja."],
  ["Mi pedido", "Hola, quisiera consultar el estado de mi pedido."],
  ["Otra consulta", "Hola, tengo una consulta sobre las rejas de MetalWolft."]
] as const;

function WhatsAppIcon() {
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="currentColor"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413Z"/></svg>;
}

export function WhatsAppAssistant() {
  const pathname = usePathname() || "/";
  const route = getAssistantRoute(pathname);
  const [open, setOpen] = useState(false);
  const [invitation, setInvitation] = useState(false);
  const [attending, setAttending] = useState<boolean | null>(null);
  const [message, setMessage] = useState("");
  const [activeTopic, setActiveTopic] = useState<string | null>(null);
  const [keyboardVisible, setKeyboardVisible] = useState(false);
  const [viewportHeight, setViewportHeight] = useState<number | null>(null);
  const bubbleRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const openRef = useRef(false);

  useEffect(() => {
    const update = () => setAttending(isWithinAttentionHours(new Date()));
    update();
    const timer = window.setInterval(update, 30_000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    let timeout: number | undefined;
    let dismiss: number | undefined;
    let remaining = assistantSettings.invitationDelayMs;
    let started = 0;
    const hasBeenShown = () => {
      try { return window.sessionStorage.getItem(assistantSettings.invitationSessionKey) === "1"; }
      catch { return true; }
    };
    const markShown = () => {
      try { window.sessionStorage.setItem(assistantSettings.invitationSessionKey, "1"); }
      catch { /* Storage may be disabled; avoid a repeated prompt in this mount. */ }
    };
    const eligible = () => document.visibilityState === "visible" &&
      !document.querySelector("input:focus, textarea:focus, select:focus, [contenteditable='true']:focus") &&
      !document.querySelector(".mw-product-configurator:focus-within");
    const pause = () => {
      if (timeout) { window.clearTimeout(timeout); timeout = undefined; remaining -= Date.now() - started; }
    };
    const schedule = () => {
      if (!route.invitation || openRef.current || hasBeenShown() || !eligible() || timeout || dismiss) return;
      started = Date.now();
      timeout = window.setTimeout(() => {
        timeout = undefined;
        if (!eligible() || openRef.current) return;
        markShown();
        setInvitation(true);
        dismiss = window.setTimeout(() => { setInvitation(false); dismiss = undefined; }, assistantSettings.invitationDurationMs);
      }, Math.max(0, remaining));
    };
    const onActivity = () => { if (eligible()) schedule(); else pause(); };
    schedule();
    document.addEventListener("visibilitychange", onActivity);
    document.addEventListener("focusin", onActivity);
    document.addEventListener("focusout", onActivity);
    return () => {
      pause();
      if (dismiss) window.clearTimeout(dismiss);
      document.removeEventListener("visibilitychange", onActivity);
      document.removeEventListener("focusin", onActivity);
      document.removeEventListener("focusout", onActivity);
      setInvitation(false);
    };
  }, [pathname, route.invitation]);

  useEffect(() => {
    if (!open) return;
    panelRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        openRef.current = false;
        bubbleRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [open]);

  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const update = () => {
      setKeyboardVisible(viewport.height < window.innerHeight * 0.72);
      setViewportHeight(viewport.height);
    };
    update();
    viewport.addEventListener("resize", update);
    return () => viewport.removeEventListener("resize", update);
  }, []);

  if (!route.enabled) return null;

  function showPanel() {
    openRef.current = true;
    setOpen(true);
    setInvitation(false);
    try { window.sessionStorage.setItem(assistantSettings.invitationSessionKey, "1"); } catch { /* Optional storage. */ }
  }

  function closePanel() {
    setOpen(false);
    openRef.current = false;
    bubbleRef.current?.focus();
  }

  return (
    <aside className={`mw-wa-assistant${keyboardVisible ? " is-keyboard-visible" : ""}`} style={viewportHeight ? { "--mw-wa-viewport-height": `${viewportHeight}px` } as CSSProperties : undefined} aria-label="Asistencia por WhatsApp">
      {open && <div className="mw-wa-panel" ref={panelRef}>
        <div className="mw-wa-panel__header">
          <Image className="mw-wa-avatar" src="/images/whatsapp-avatar.webp" alt="" width={48} height={48} />
          <div className="mw-wa-panel__identity"><strong>MetalWolft</strong><span>Habla con tu fabricante</span></div>
          <button type="button" className="mw-wa-close" aria-label="Cerrar asistencia" onClick={closePanel}>×</button>
        </div>
        <div className="mw-wa-panel__body">
          <p className="mw-wa-intro"><strong>¡Hola! 👋</strong><span>¿Necesitas ayuda con tus rejas? Cuéntanos.</span></p>
          {attending !== null && <p className={`mw-wa-hours${attending ? " is-open" : ""}`}><span aria-hidden="true" />{attending ? "Estamos en horario de atención" : "Te responderemos en nuestro próximo horario de atención"}</p>}
          <fieldset className="mw-wa-topics"><legend>¿Sobre qué necesitas ayuda?</legend><div>{topics.map(([label, draft]) => <button key={label} type="button" aria-pressed={activeTopic === label} onClick={() => { setActiveTopic(label); setMessage(draft); }}>{label}</button>)}</div></fieldset>
          <label className="mw-wa-message" htmlFor="mw-wa-message">Tu consulta<textarea id="mw-wa-message" value={message} onChange={(event) => setMessage(event.target.value)} rows={3} placeholder="Escribe tu consulta aquí" /></label>
        </div>
        <div className="mw-wa-panel__footer"><a className="mw-wa-submit" href={buildAssistantWhatsAppUrl(contactLinks.whatsapp, message || "Hola, tengo una consulta para MetalWolft.")} target="_blank" rel="noopener noreferrer"><WhatsAppIcon />Continuar en WhatsApp</a><p>Lunes a viernes · 08:00–19:00</p></div>
      </div>}
      {!open && invitation && route.invitation && <div className="mw-wa-invitation" role="status"><span>{route.invitation}</span><button type="button" aria-label="Cerrar invitación" onClick={() => setInvitation(false)}>×</button><button type="button" onClick={showPanel}>Consultar</button></div>}
      <button ref={bubbleRef} type="button" className="mw-wa-bubble" aria-label={open ? "Cerrar asistencia por WhatsApp" : "Abrir asistencia por WhatsApp"} aria-expanded={open} onClick={() => open ? closePanel() : showPanel()}><WhatsAppIcon /></button>
    </aside>
  );
}
