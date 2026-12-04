"use client";

import { usePathname } from "next/navigation";
import Image from "next/image";
import type { CSSProperties, TouchEvent as ReactTouchEvent } from "react";
import { useEffect, useRef, useState } from "react";
import { assistantSettings, buildAssistantWhatsAppUrl, getAssistantRoute, isWithinAttentionHours, shouldCloseAssistantSwipe } from "@/lib/whatsapp-assistant";
import { pushGtmEvent } from "@/lib/analytics";
import { contactLinks } from "@/lib/contact";
import { whatsappAvatarDataUrl } from "@/lib/whatsapp-avatar-data";

const topics = [
  ["Tomar medidas", "Hola, necesito ayuda para tomar las medidas de mi reja."],
  ["Elegir mi reja", "Hola, necesito ayuda para elegir el modelo de reja adecuado."],
  ["Instalación", "Hola, tengo una duda sobre la instalación de una reja."],
  ["Mi pedido", "Hola, quisiera consultar el estado de mi pedido."],
  ["Otra consulta", "Hola, tengo una consulta sobre las rejas de MetalWolft."]
] as const;

type PanelPhase = "entering" | "open" | "closing" | null;
const PANEL_CLOSE_MS = 430;
const INVITATION_EXIT_MS = 220;

function WhatsAppIcon() {
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="currentColor"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413Z"/></svg>;
}

export function WhatsAppAssistant() {
  const pathname = usePathname() || "/";
  const [configuratorInteracted, setConfiguratorInteracted] = useState(false);
  const route = getAssistantRoute(pathname, configuratorInteracted);
  const [panelPhase, setPanelPhase] = useState<PanelPhase>(null);
  const open = panelPhase === "entering" || panelPhase === "open";
  const [invitation, setInvitation] = useState<"visible" | "leaving" | null>(null);
  const [attending, setAttending] = useState<boolean | null>(null);
  const [message, setMessage] = useState("");
  const [activeTopic, setActiveTopic] = useState<string | null>(null);
  const [keyboardVisible, setKeyboardVisible] = useState(false);
  const [viewportHeight, setViewportHeight] = useState<number | null>(null);
  const bubbleRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const panelPhaseRef = useRef<PanelPhase>(null);
  const panelCloseTimerRef = useRef<number | undefined>(undefined);
  const swipeRef = useRef<{ identifier: number; startX: number; startY: number; scrollY: number } | null>(null);
  const openRef = useRef(false);
  const routeRef = useRef(route);
  const invitationRef = useRef(false);
  const seenRef = useRef(false);
  const keyboardVisibleRef = useRef(false);
  const remainingRef = useRef<number>(assistantSettings.INVITATION_DELAY_MS);
  const reevaluateRef = useRef<() => void>(() => {});
  const hideInvitationRef = useRef<() => void>(() => {});
  const exitInvitationRef = useRef<() => void>(() => {});
  routeRef.current = route;

  useEffect(() => {
    if (!route.enabled) return;
    const avatar = new window.Image();
    avatar.src = whatsappAvatarDataUrl;
    void avatar.decode().catch(() => {});
  }, [route.enabled]);

  useEffect(() => {
    if (panelPhase === "entering" && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      panelPhaseRef.current = "open";
      setPanelPhase("open");
    }
  }, [panelPhase]);

  useEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    // React's delegated touch listener may be passive; cancel only eligible gestures on this panel.
    const preventDocumentScroll = (event: TouchEvent) => {
      const swipe = swipeRef.current;
      if (!swipe || event.touches.length !== 1 || event.touches[0].identifier !== swipe.identifier) return;
      if (window.getSelection()?.toString()) {
        swipeRef.current = null;
        return;
      }
      if (event.cancelable) event.preventDefault();
    };
    panel.addEventListener("touchmove", preventDocumentScroll, { passive: false });
    return () => panel.removeEventListener("touchmove", preventDocumentScroll);
  }, [panelPhase]);

  useEffect(() => () => {
    if (panelCloseTimerRef.current !== undefined) window.clearTimeout(panelCloseTimerRef.current);
  }, []);

  useEffect(() => {
    const update = () => setAttending(isWithinAttentionHours(new Date()));
    update();
    const timer = window.setInterval(update, 30_000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    let timeout: number | undefined;
    let dismiss: number | undefined;
    let exit: number | undefined;
    let started = 0;
    let disposed = false;
    try { seenRef.current = window.sessionStorage.getItem(assistantSettings.invitationSessionKey) === "1"; }
    catch { seenRef.current = true; }
    const markShown = () => {
      seenRef.current = true;
      try { window.sessionStorage.setItem(assistantSettings.invitationSessionKey, "1"); }
      catch { /* The in-memory flag still prevents repeat invitations. */ }
    };
    const eligible = () => routeRef.current.enabled && !openRef.current &&
      document.visibilityState === "visible" && !keyboardVisibleRef.current &&
      !document.activeElement?.matches("input, textarea, select, [contenteditable='true']") &&
      !document.querySelector(".mw-cookie-consent, [role='dialog'], [aria-modal='true'], [role='listbox'], .mw-product-configurator:focus-within");
    const pause = () => {
      if (timeout !== undefined) {
        window.clearTimeout(timeout);
        timeout = undefined;
        remainingRef.current = Math.max(0, remainingRef.current - (performance.now() - started));
      }
    };
    const hide = () => {
      if (dismiss !== undefined) window.clearTimeout(dismiss);
      if (exit !== undefined) window.clearTimeout(exit);
      dismiss = undefined;
      exit = undefined;
      invitationRef.current = false;
      setInvitation(null);
    };
    const beginExit = () => {
      if (!invitationRef.current || exit !== undefined) return;
      if (dismiss !== undefined) window.clearTimeout(dismiss);
      dismiss = undefined;
      setInvitation("leaving");
      exit = window.setTimeout(hide, window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : INVITATION_EXIT_MS);
    };
    hideInvitationRef.current = hide;
    exitInvitationRef.current = beginExit;
    const schedule = () => {
      if (seenRef.current || invitationRef.current || !eligible() || timeout !== undefined) return;
      started = performance.now();
      timeout = window.setTimeout(() => {
        timeout = undefined;
        remainingRef.current = 0;
        if (!eligible() || seenRef.current) return;
        markShown();
        invitationRef.current = true;
        setInvitation("visible");
        pushGtmEvent({ event: "whatsapp_invitation_impression", page_context: routeRef.current.context });
        dismiss = window.setTimeout(beginExit, assistantSettings.INVITATION_DURATION_MS);
      }, remainingRef.current);
    };
    const onActivity = () => {
      if (disposed) return;
      if (!eligible()) {
        pause();
        if (invitationRef.current) hide();
      } else schedule();
    };
    reevaluateRef.current = onActivity;
    schedule();
    document.addEventListener("visibilitychange", onActivity);
    document.addEventListener("focusin", onActivity);
    const onFocusOut = () => queueMicrotask(onActivity);
    document.addEventListener("focusout", onFocusOut);
    document.addEventListener("pointerup", onActivity);
    document.addEventListener("keyup", onActivity);
    const observer = new MutationObserver(onActivity);
    observer.observe(document.body, { childList: true, subtree: true });
    return () => {
      disposed = true;
      pause();
      if (dismiss !== undefined) window.clearTimeout(dismiss);
      if (exit !== undefined) window.clearTimeout(exit);
      document.removeEventListener("visibilitychange", onActivity);
      document.removeEventListener("focusin", onActivity);
      document.removeEventListener("focusout", onFocusOut);
      document.removeEventListener("pointerup", onActivity);
      document.removeEventListener("keyup", onActivity);
      observer.disconnect();
      reevaluateRef.current = () => {};
      hideInvitationRef.current = () => {};
      exitInvitationRef.current = () => {};
    };
  }, []);

  useEffect(() => {
    setConfiguratorInteracted(false);
    reevaluateRef.current();
  }, [pathname]);

  useEffect(() => { reevaluateRef.current(); }, [configuratorInteracted]);

  useEffect(() => {
    const onInteraction = (event: Event) => {
      if (event.target instanceof Element && event.target.closest(".mw-product-configurator")) {
        setConfiguratorInteracted(true);
      }
    };
    document.addEventListener("pointerdown", onInteraction);
    document.addEventListener("focusin", onInteraction);
    return () => {
      document.removeEventListener("pointerdown", onInteraction);
      document.removeEventListener("focusin", onInteraction);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    panelRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        closePanel();
      }
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [open]);

  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const update = () => {
      const visible = viewport.height < window.innerHeight * 0.72;
      keyboardVisibleRef.current = visible;
      setKeyboardVisible(visible);
      setViewportHeight(viewport.height);
      reevaluateRef.current();
    };
    update();
    viewport.addEventListener("resize", update);
    return () => viewport.removeEventListener("resize", update);
  }, []);

  if (!route.enabled) return null;

  function showPanel() {
    if (panelCloseTimerRef.current !== undefined) {
      window.clearTimeout(panelCloseTimerRef.current);
      panelCloseTimerRef.current = undefined;
    }
    openRef.current = true;
    swipeRef.current = null;
    seenRef.current = true;
    reevaluateRef.current();
    if (panelPhaseRef.current !== "open" && panelPhaseRef.current !== "entering") {
      panelPhaseRef.current = "entering";
      setPanelPhase("entering");
    }
    hideInvitationRef.current();
    try { window.sessionStorage.setItem(assistantSettings.invitationSessionKey, "1"); } catch { /* Optional storage. */ }
  }

  function closePanel() {
    if (!openRef.current) return;
    swipeRef.current = null;
    openRef.current = false;
    panelPhaseRef.current = "closing";
    setPanelPhase("closing");
    panelCloseTimerRef.current = window.setTimeout(() => {
      if (panelPhaseRef.current === "closing") {
        panelPhaseRef.current = null;
        setPanelPhase(null);
      }
      panelCloseTimerRef.current = undefined;
    }, window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : PANEL_CLOSE_MS);
    bubbleRef.current?.focus();
  }

  function openFromInvitation() {
    pushGtmEvent({ event: "whatsapp_invitation_click", page_context: route.context });
    showPanel();
  }

  function dismissInvitation() {
    pushGtmEvent({ event: "whatsapp_invitation_dismiss", page_context: route.context });
    exitInvitationRef.current();
  }

  function onPanelTouchStart(event: ReactTouchEvent<HTMLDivElement>) {
    swipeRef.current = null;
    if (event.touches.length !== 1 || keyboardVisible ||
        !window.matchMedia("(max-width: 640px)").matches || panelPhaseRef.current !== "open" ||
        !(event.target instanceof Element) ||
        event.target.closest("button, a, input, textarea, select, label, [contenteditable], [role='button']") ||
        window.getSelection()?.toString()) return;

    const body = panelRef.current?.querySelector<HTMLElement>(".mw-wa-panel__body");
    if (body?.contains(event.target) && body.scrollHeight > body.clientHeight + 1) return;

    const touch = event.touches[0];
    swipeRef.current = { identifier: touch.identifier, startX: touch.clientX, startY: touch.clientY, scrollY: window.scrollY };
  }

  function onPanelTouchMove(event: ReactTouchEvent<HTMLDivElement>) {
    if (event.touches.length !== 1) swipeRef.current = null;
  }

  function onPanelTouchEnd(event: ReactTouchEvent<HTMLDivElement>) {
    const swipe = swipeRef.current;
    swipeRef.current = null;
    if (!swipe || event.touches.length || panelPhaseRef.current !== "open" ||
        window.scrollY !== swipe.scrollY || window.getSelection()?.toString()) return;
    const touch = Array.from(event.changedTouches).find((item) => item.identifier === swipe.identifier);
    if (touch && shouldCloseAssistantSwipe(touch.clientX - swipe.startX, touch.clientY - swipe.startY)) closePanel();
  }

  function onPanelTouchCancel() {
    swipeRef.current = null;
  }

  return (
    <aside className={`mw-wa-assistant${keyboardVisible ? " is-keyboard-visible" : ""}`} style={viewportHeight ? { "--mw-wa-viewport-height": `${viewportHeight}px` } as CSSProperties : undefined} aria-label="Asistencia por WhatsApp">
      {panelPhase && <div className={`mw-wa-panel${panelPhase === "entering" ? " is-entering" : ""}${panelPhase === "closing" ? " is-closing" : ""}`} ref={panelRef} aria-hidden={panelPhase === "closing"} inert={panelPhase === "closing"} onTouchStart={onPanelTouchStart} onTouchMove={onPanelTouchMove} onTouchEnd={onPanelTouchEnd} onTouchCancel={onPanelTouchCancel} onAnimationEnd={(event) => { if (event.target === event.currentTarget && panelPhaseRef.current === "entering") { panelPhaseRef.current = "open"; setPanelPhase("open"); } }}>
        <span className="mw-wa-panel__fold" aria-hidden="true" />
        <div className="mw-wa-panel__header">
          <Image className="mw-wa-avatar" src={whatsappAvatarDataUrl} alt="" width={48} height={48} loading="eager" unoptimized />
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
      {!open && invitation && route.enabled && <div className={`mw-wa-invitation${invitation === "leaving" ? " is-leaving" : ""}`} role="status">
        <button className="mw-wa-invitation__open" type="button" onClick={openFromInvitation}>
          <Image className="mw-wa-invitation__avatar" src={whatsappAvatarDataUrl} alt="" width={42} height={42} loading="eager" unoptimized />
          <span className="mw-wa-invitation__copy"><strong>{route.invitation}</strong><span>Habla con tu fabricante</span></span>
        </button>
        <button className="mw-wa-invitation__close" type="button" aria-label="Cerrar invitación" onClick={dismissInvitation}>×</button>
      </div>}
      <button ref={bubbleRef} type="button" className="mw-wa-bubble" aria-label={open ? "Cerrar asistencia por WhatsApp" : "Abrir asistencia por WhatsApp"} aria-expanded={open} onClick={() => open ? closePanel() : showPanel()}><WhatsAppIcon /></button>
    </aside>
  );
}
