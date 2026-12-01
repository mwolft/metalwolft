"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { assistantSettings, buildAssistantWhatsAppUrl, getAssistantRoute, isWithinAttentionHours } from "@/lib/whatsapp-assistant";
import { contactLinks } from "@/lib/contact";

const topics = [
  ["Ayuda con las medidas", "Hola, necesito ayuda para tomar las medidas de mi reja."],
  ["Elegir mi reja", "Hola, necesito ayuda para elegir el modelo de reja adecuado."],
  ["Dudas sobre instalación", "Hola, tengo una duda sobre la instalación de una reja."],
  ["Consultar mi pedido", "Hola, quisiera consultar el estado de mi pedido."],
  ["Otra consulta", "Hola, tengo una consulta sobre las rejas de MetalWolft."]
] as const;

function WhatsAppIcon() {
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none"><path d="M20.2 11.6a8.2 8.2 0 0 1-12 7.3L4 20l1.2-4a8.2 8.2 0 1 1 15-4.4Z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round"/><path d="M8.8 8.7c.2-.5.4-.5.7-.5h.5c.2 0 .4.1.5.4l.8 1.8c.1.2 0 .4-.1.6l-.6.7a6.3 6.3 0 0 0 2.5 2.4l.7-.7c.2-.2.4-.2.6-.1l1.8.8c.3.1.4.3.4.5v.5c0 .4-.1.6-.5.8-.5.2-1.6.4-3.7-.7-2.1-1.1-3.6-3-4-4.1-.4-1.1-.1-1.7.4-2Z" fill="currentColor"/></svg>;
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
    const update = () => setKeyboardVisible(viewport.height < window.innerHeight * 0.72);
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
    <aside className={`mw-wa-assistant${keyboardVisible ? " is-keyboard-visible" : ""}`} aria-label="Asistencia por WhatsApp">
      {open && <div className="mw-wa-panel" ref={panelRef}>
        <div className="mw-wa-panel__header">
          <div><strong>MetalWolft</strong><span>Atención directa de tu fabricante</span></div>
          <button type="button" className="mw-wa-close" aria-label="Cerrar asistencia" onClick={closePanel}>×</button>
        </div>
        <div className="mw-wa-panel__body">
          <p className="mw-wa-intro">¡Hola! 👋 Habla directamente con tu fabricante de rejas. ¿En qué podemos ayudarte?</p>
          <p className="mw-wa-response">Te responderemos lo antes posible.</p>
          {attending !== null && <p className={`mw-wa-hours${attending ? " is-open" : ""}`}><span aria-hidden="true" />{attending ? "Horario de atención" : "Fuera de horario"}</p>}
          {attending === false && <p className="mw-wa-response">Déjanos tu consulta y te responderemos en nuestro próximo horario de atención. Lunes a viernes, 08:00–19:00 (hora peninsular).</p>}
          <fieldset className="mw-wa-topics"><legend>¿Sobre qué necesitas ayuda?</legend><div>{topics.map(([label, draft]) => <button key={label} type="button" aria-pressed={activeTopic === label} onClick={() => { setActiveTopic(label); setMessage(draft); }}>{label}</button>)}</div></fieldset>
          <label className="mw-wa-message" htmlFor="mw-wa-message">Tu consulta<textarea id="mw-wa-message" value={message} onChange={(event) => setMessage(event.target.value)} rows={3} placeholder="Escribe tu consulta aquí" /></label>
          <a className="mw-wa-submit" href={buildAssistantWhatsAppUrl(contactLinks.whatsapp, message || "Hola, tengo una consulta para MetalWolft.")} target="_blank" rel="noopener noreferrer"><WhatsAppIcon />{attending ? "Continuar en WhatsApp" : "Dejar una consulta"}</a>
        </div>
      </div>}
      {!open && invitation && route.invitation && <div className="mw-wa-invitation" role="status"><span>{route.invitation}</span><button type="button" aria-label="Cerrar invitación" onClick={() => setInvitation(false)}>×</button><button type="button" onClick={showPanel}>Consultar</button></div>}
      <button ref={bubbleRef} type="button" className="mw-wa-bubble" aria-label={open ? "Cerrar asistencia por WhatsApp" : "Abrir asistencia por WhatsApp"} aria-expanded={open} onClick={() => open ? closePanel() : showPanel()}><WhatsAppIcon /></button>
    </aside>
  );
}
