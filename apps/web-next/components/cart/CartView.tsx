"use client";

import Image from "next/image";
import Link from "next/link";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode
} from "react";
import { useRouter } from "next/navigation";
import { clearSession, getToken } from "@/lib/auth-client";
import {
  type CartItem,
  acknowledgeCartPrices,
  CartClientError,
  clearCart,
  deleteCartItem,
  getCart,
  isSessionError,
  updateCartItemQuantity
} from "@/lib/cart-client";
import { getCheckoutQuote, type CheckoutQuote } from "@/lib/checkout-client";
import { downloadCartBudget } from "@/lib/cart-budget-client";
import { loadStoredCheckoutDiscountCode } from "@/lib/checkout-discount";
import {
  PRODUCT_UNAVAILABLE_MESSAGE,
  isAvailableForSale
} from "@/lib/product-lifecycle";
import { getColorVisual } from "@/lib/configurator-options";
import { DESIGN_SERVICE_MARKETING } from "@/lib/design-service-marketing";
import { buildDesignServiceSeedHref } from "@/lib/design-service-seed";

type CartColorStyle = CSSProperties & {
  "--mw-cart-config-color": string;
};

const colorLabels: Record<string, string> = {
  satinado_blanco: "Blanco liso",
  satinado_negro: "Negro liso",
  satinado_gris: "Gris medio liso",
  satinado_verde: "Verde carruajes liso",
  forja_negro: "Negro forja",
  forja_gris: "Gris acero forja",
  forja_marron: "Marrón castaño forja",
  forja_azul: "Azul forja",
  forja_verde: "Verde bronce forja",
  forja_dorado: "Dorado forja"
};

function formatCurrency(value: number) {
  return new Intl.NumberFormat("es-ES", {
    style: "currency",
    currency: "EUR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  }).format(value);
}

function formatDimension(value: number | null) {
  return typeof value === "number" ? `${value.toLocaleString("es-ES")} cm` : "-";
}

function formatColor(value: string | null) {
  if (!value) {
    return "-";
  }

  return colorLabels[value] || value.replace(/_/g, " ");
}

function cartLineKey(item: CartItem) {
  return [
    item.id,
    item.producto_id,
    item.alto,
    item.ancho,
    item.anclaje,
    item.color,
    item.screw_option
  ].join("|");
}

function productHref(item: CartItem) {
  return item.category_slug && item.slug ? `/${item.category_slug}/${item.slug}` : null;
}

function designPreviewHref(item: CartItem) {
  if (
    (item.line_type !== undefined && item.line_type !== "physical") ||
    !item.slug ||
    !Number.isFinite(item.alto) ||
    !Number.isFinite(item.ancho) ||
    item.alto === null ||
    item.ancho === null
  ) {
    return null;
  }

  return buildDesignServiceSeedHref({
    product_slug: item.slug,
    width_cm: item.ancho,
    height_cm: item.alto
  }, "cart");
}

function formatDesignPreviewDimensions(item: CartItem) {
  if (!Number.isFinite(item.alto) || !Number.isFinite(item.ancho) || item.alto === null || item.ancho === null) {
    return null;
  }

  return `${item.alto.toLocaleString("es-ES")} × ${item.ancho.toLocaleString("es-ES")} cm`;
}

export function CartView({ deliveryEstimate }: { deliveryEstimate?: ReactNode }) {
  const router = useRouter();
  const [items, setItems] = useState<CartItem[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "empty" | "unauthenticated" | "error">(
    "loading"
  );
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [checkoutQuote, setCheckoutQuote] = useState<CheckoutQuote | null>(null);
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; message: string } | null>(
    null
  );
  const [isDownloadingBudget, setIsDownloadingBudget] = useState(false);
  const checkoutQuoteRequestVersion = useRef(0);
  const isBusy = pendingAction !== null;
  const hasUnavailableItems = items.some((item) => !isAvailableForSale(item) || item.current_unit_price === null || Boolean(item.price_error));
  const changedItems = items.filter((item) => item.price_difference !== null && item.price_difference !== undefined && Math.abs(item.price_difference) >= 0.01);

  const subtotal = useMemo(
    () =>
      items.reduce(
        (total, item) => total + Number(item.current_unit_price === undefined ? item.precio_total : item.current_unit_price ?? 0) * Number(item.quantity || 1),
        0
      ),
    [items]
  );

  function clearCheckoutQuote() {
    checkoutQuoteRequestVersion.current += 1;
    setCheckoutQuote(null);
  }

  function refreshCheckoutQuote(token: string) {
    const requestVersion = checkoutQuoteRequestVersion.current + 1;
    checkoutQuoteRequestVersion.current = requestVersion;
    setCheckoutQuote(null);

    void getCheckoutQuote(token)
      .then((quote) => {
        if (checkoutQuoteRequestVersion.current === requestVersion) {
          const hasValidAmounts =
            Number.isFinite(quote.shipping_cost) &&
            quote.shipping_cost >= 0 &&
            Number.isFinite(quote.total_amount) &&
            quote.total_amount >= 0;
          setCheckoutQuote(hasValidAmounts ? quote : null);
        }
      })
      .catch(() => {
        if (checkoutQuoteRequestVersion.current === requestVersion) {
          setCheckoutQuote(null);
        }
      });
  }

  function redirectToLogin(message = "Tu sesión ha caducado. Vuelve a iniciar sesión.") {
    clearSession();
    setItems([]);
    clearCheckoutQuote();
    setStatus("unauthenticated");
    setFeedback({ type: "error", message });
    window.setTimeout(() => {
      router.replace("/login?next=/cart");
    }, 900);
  }

  function handleCartError(error: unknown) {
    if (isSessionError(error)) {
      redirectToLogin();
      return;
    }

    setFeedback({
      type: "error",
      message:
        error instanceof CartClientError && error.status === 0
          ? "No se pudo conectar con la API. Inténtalo de nuevo."
          : "No se pudo actualizar el carrito. Inténtalo de nuevo."
    });
    setStatus((current) => (current === "loading" ? "error" : current));
  }

  useEffect(() => {
    let isActive = true;
    const token = getToken();

    if (!token) {
      setStatus("unauthenticated");
      return;
    }

    getCart(token)
      .then((cartItems) => {
        if (!isActive) {
          return;
        }

        setItems(cartItems);
        setStatus(cartItems.length > 0 ? "ready" : "empty");
        if (cartItems.length > 0) {
          refreshCheckoutQuote(token);
        } else {
          clearCheckoutQuote();
        }
      })
      .catch((error) => {
        if (isActive) {
          handleCartError(error);
        }
      });

    return () => {
      isActive = false;
      checkoutQuoteRequestVersion.current += 1;
    };
  }, []);

  async function changeQuantity(item: CartItem, quantity: number) {
    if (isBusy) {
      return;
    }

    if (quantity < 1) {
      await removeItem(item);
      return;
    }

    if (!isAvailableForSale(item)) {
      setFeedback({ type: "error", message: PRODUCT_UNAVAILABLE_MESSAGE });
      return;
    }

    const token = getToken();
    if (!token) {
      redirectToLogin("Inicia sesión para modificar el carrito.");
      return;
    }

    const actionKey = cartLineKey(item);
    setPendingAction(actionKey);
    setFeedback(null);

    try {
      const updatedCart = await updateCartItemQuantity(token, item, quantity);
      setItems(updatedCart);
      setStatus(updatedCart.length > 0 ? "ready" : "empty");
      refreshCheckoutQuote(token);
      setFeedback({ type: "success", message: "Cantidad actualizada." });
    } catch (error) {
      handleCartError(error);
    } finally {
      setPendingAction(null);
    }
  }

  async function acknowledgePrices() {
    if (isBusy || changedItems.length === 0) return;
    const token = getToken();
    if (!token) {
      redirectToLogin();
      return;
    }
    setPendingAction("prices");
    setFeedback(null);
    try {
      const updated = await acknowledgeCartPrices(token, items);
      setItems(updated);
      refreshCheckoutQuote(token);
    } catch (error) {
      if (error instanceof CartClientError && error.status === 409) {
        try {
          const fresh = error.items ?? await getCart(token);
          setItems(fresh);
          refreshCheckoutQuote(token);
          setFeedback({ type: "error", message: "El carrito o las tarifas han cambiado. Revisa los precios actuales." });
        } catch (refreshError) {
          handleCartError(refreshError);
        }
      } else {
        handleCartError(error);
      }
    } finally {
      setPendingAction(null);
    }
  }

  async function removeItem(item: CartItem) {
    if (isBusy) {
      return;
    }

    const token = getToken();
    if (!token) {
      redirectToLogin("Inicia sesión para modificar el carrito.");
      return;
    }

    const actionKey = `remove:${cartLineKey(item)}`;
    setPendingAction(actionKey);
    setFeedback(null);

    try {
      const updatedCart = await deleteCartItem(token, item);
      setItems(updatedCart);
      setStatus(updatedCart.length > 0 ? "ready" : "empty");
      if (updatedCart.length > 0) {
        refreshCheckoutQuote(token);
      } else {
        clearCheckoutQuote();
      }
      setFeedback({ type: "success", message: "Producto eliminado del carrito." });
    } catch (error) {
      handleCartError(error);
    } finally {
      setPendingAction(null);
    }
  }

  async function handleClearCart() {
    if (isBusy || items.length === 0) {
      return;
    }

    if (!window.confirm("¿Vaciar todo el carrito?")) {
      return;
    }

    const token = getToken();
    if (!token) {
      redirectToLogin("Inicia sesión para modificar el carrito.");
      return;
    }

    setPendingAction("clear");
    setFeedback(null);

    try {
      await clearCart(token);
      setItems([]);
      clearCheckoutQuote();
      setStatus("empty");
      setFeedback({ type: "success", message: "Carrito vaciado correctamente." });
    } catch (error) {
      handleCartError(error);
    } finally {
      setPendingAction(null);
    }
  }

  async function handleDownloadBudget() {
    if (isDownloadingBudget || checkoutQuote === null) {
      return;
    }

    const token = getToken();
    if (!token) {
      redirectToLogin("Inicia sesión para descargar el presupuesto.");
      return;
    }

    setIsDownloadingBudget(true);
    setFeedback(null);
    try {
      const { blob, filename } = await downloadCartBudget(
        token,
        loadStoredCheckoutDiscountCode()
      );
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch (error) {
      if (isSessionError(error)) {
        redirectToLogin();
        return;
      }
      setFeedback({
        type: "error",
        message: error instanceof CartClientError ? error.message : "No se pudo generar el presupuesto."
      });
    } finally {
      setIsDownloadingBudget(false);
    }
  }

  if (status === "loading") {
    return <CartState title="Cargando carrito" description="Estamos recuperando tus productos." />;
  }

  if (status === "unauthenticated") {
    return (
      <CartState
        title="Inicia sesión para ver tu carrito"
        description="Tu carrito está asociado a tu cuenta de MetalWolft."
      >
        <Link className="mw-button mw-button--primary" href="/login?next=/cart">
          Iniciar sesión
        </Link>
        <Link className="mw-button mw-button--secondary" href="/rejas-para-ventanas">
          Seguir comprando
        </Link>
      </CartState>
    );
  }

  if (status === "error") {
    return (
      <CartState
        title="No se pudo cargar el carrito"
        description="Inténtalo de nuevo en unos segundos o vuelve al catálogo."
      >
        <button className="mw-button mw-button--primary" type="button" onClick={() => window.location.reload()}>
          Reintentar
        </button>
        <Link className="mw-button mw-button--secondary" href="/rejas-para-ventanas">
          Ver catálogo
        </Link>
      </CartState>
    );
  }

  if (status === "empty") {
    return (
      <CartState
        title="Tu carrito está vacío"
        description="Elige un modelo de reja para ventanas y configura tus medidas."
      >
        <Link className="mw-button mw-button--primary" href="/rejas-para-ventanas">
          Ver rejas para ventanas
        </Link>
      </CartState>
    );
  }

  return (
    <section className="mw-cart-layout" aria-label="Carrito de compra">
      <div className="mw-cart-list">
        <div className="mw-cart-toolbar">
          <p>{items.length === 1 ? "1 línea en el carrito" : `${items.length} líneas en el carrito`}</p>
          <button
            className="mw-cart-clear"
            disabled={isBusy}
            onClick={handleClearCart}
            type="button"
          >
            Vaciar carrito
          </button>
        </div>

        {feedback ? (
          <p
            aria-live="polite"
            className={`mw-alert ${
              feedback.type === "success" ? "mw-alert--success" : "mw-alert--error"
            }`}
          >
            {feedback.message}
          </p>
        ) : null}

        {changedItems.length > 0 ? (
          <div className="mw-cart-price-notice" role="status">
            <svg className="mw-cart-price-notice__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 11v5M12 8h.01" strokeLinecap="round" />
            </svg>
            <div className="mw-cart-price-notice__copy">
              <strong>Hemos actualizado el precio de {changedItems.length === 1 ? "tu reja" : "tus rejas"}</strong>
              <p>Tu carrito ya refleja el precio vigente</p>
            </div>
            <button type="button" disabled={isBusy} onClick={acknowledgePrices}>Entendido</button>
          </div>
        ) : null}

        {items.map((item) => {
          const key = cartLineKey(item);
          const href = productHref(item);
          const designPreviewLink = designPreviewHref(item);
          const designPreviewDimensions = formatDesignPreviewDimensions(item);
          const quantity = Number(item.quantity || 1);
          const lineTotal = Number(item.current_unit_price === undefined ? item.precio_total : item.current_unit_price ?? 0) * quantity;
          const availableForSale = isAvailableForSale(item);
          const colorVisual = getColorVisual(item.color ?? "");
          const screwLength = Number(item.screw_length_mm);
          const screwLengthLabel = Number.isFinite(screwLength) && screwLength > 0
            ? `Longitud tornillos: ${screwLength.toLocaleString("es-ES")} mm`
            : null;

          return (
            <article className="mw-cart-line" key={key}>
              <div className="mw-cart-line__media">
                {item.imagen ? (
                  <img src={item.imagen} alt={item.nombre} loading="lazy" />
                ) : (
                  <span aria-hidden="true">MW</span>
                )}
              </div>

              <div className="mw-cart-line__content">
                <div className="mw-cart-line__heading">
                  <div>
                    <p className="mw-note">Producto</p>
                    <h2>
                      {href ? <Link href={href}>{item.nombre}</Link> : item.nombre}
                    </h2>
                    {!availableForSale ? (
                      <p className="mw-alert" role="status">
                        {PRODUCT_UNAVAILABLE_MESSAGE}
                      </p>
                    ) : null}
                    {item.price_error ? <p className="mw-alert" role="alert">No podemos cotizar esta configuración. Revísala antes de comprar.</p> : null}
                  </div>
                  <div className="mw-cart-line__prices">
                    <div className="mw-cart-line__unit-prices">
                      {item.price_difference !== null && item.price_difference !== undefined && Math.abs(item.price_difference) >= 0.01 ? (
                        <del className="mw-cart-price-previous">{formatCurrency(item.stored_unit_price ?? item.precio_total)} / unidad</del>
                      ) : null}
                      <span>{item.current_unit_price === null ? "Precio no disponible" : `${formatCurrency(item.current_unit_price ?? item.precio_total)} / unidad`}</span>
                    </div>
                    {item.current_unit_price !== null ? <strong>{formatCurrency(lineTotal)}</strong> : null}
                  </div>
                </div>

                <dl className="mw-cart-config">
                  <div>
                    <dt>
                      <span>Alto</span>
                      <Image
                        alt=""
                        className="mw-cart-config__icon"
                        height={35}
                        src="/icons/alto.webp"
                        width={35}
                      />
                    </dt>
                    <dd>{formatDimension(item.alto)}</dd>
                  </div>
                  <div>
                    <dt>
                      <span>Ancho</span>
                      <Image
                        alt=""
                        className="mw-cart-config__icon"
                        height={35}
                        src="/icons/ancho.webp"
                        width={35}
                      />
                    </dt>
                    <dd>{formatDimension(item.ancho)}</dd>
                  </div>
                  <div>
                    <dt>
                      <span>Instalación</span>
                      <Image
                        alt=""
                        className="mw-cart-config__icon"
                        height={35}
                        src="/icons/anclaje.webp"
                        width={35}
                      />
                    </dt>
                    <dd>
                      {item.anclaje || "-"}
                      {screwLengthLabel ? (
                        <small className="mw-cart-config__secondary">{screwLengthLabel}</small>
                      ) : null}
                    </dd>
                  </div>
                  <div>
                    <dt>Color</dt>
                    <dd>
                      {formatColor(item.color)}
                      <small className="mw-cart-config__secondary">
                        Acabado: esmalte sintético
                      </small>
                    </dd>
                    <span
                      aria-hidden="true"
                      className={`mw-cart-config__color-swatch${
                        colorVisual.swatchClass === "forja"
                          ? " mw-cart-config__color-swatch--forja"
                          : ""
                      }`}
                      style={
                        { "--mw-cart-config-color": colorVisual.hex } as CartColorStyle
                      }
                    />
                  </div>
                </dl>

                {designPreviewLink && designPreviewDimensions ? (
                  <aside className="mw-cart-design-preview" aria-label="Diseño previo a medida">
                    <div className="mw-cart-design-preview__copy">
                      <div className="mw-cart-design-preview__heading">
                        <p className="mw-cart-design-preview__title">¿Quieres ver sus proporciones antes de encargarla?</p>
                        <span className="mw-cart-design-preview__separator" aria-hidden="true">·</span>
                        <Link className="mw-cart-design-preview__link" href={designPreviewLink}>
                          Preparar diseño previo <span aria-hidden="true">→</span>
                        </Link>
                      </div>
                      <p className="mw-cart-design-preview__detail">
                        Diseño previo {designPreviewDimensions} · {DESIGN_SERVICE_MARKETING.startingPrice.replace(" IVA incluido", "")}
                      </p>
                      <p className="mw-cart-design-preview__detail">Servicio opcional, no necesario para finalizar tu compra.</p>
                    </div>
                  </aside>
                ) : null}

                <div className="mw-cart-line__actions">
                  <div className="mw-cart-quantity" aria-label={`Cantidad de ${item.nombre}`}>
                    <button
                      aria-label={`Reducir cantidad de ${item.nombre}`}
                      disabled={isBusy || !availableForSale}
                      onClick={() => changeQuantity(item, quantity - 1)}
                      type="button"
                    >
                      -
                    </button>
                    <span aria-live="polite">{quantity}</span>
                    <button
                      aria-label={`Aumentar cantidad de ${item.nombre}`}
                      disabled={isBusy || !availableForSale}
                      onClick={() => changeQuantity(item, quantity + 1)}
                      type="button"
                    >
                      +
                    </button>
                  </div>
                  <button
                    className="mw-cart-remove"
                    disabled={isBusy}
                    onClick={() => removeItem(item)}
                    type="button"
                  >
                    Eliminar
                  </button>
                </div>
              </div>
            </article>
          );
        })}
      </div>

      <aside className="mw-cart-summary" aria-label="Resumen del carrito">
        <p className="mw-note">Resumen</p>
        <h2>Subtotal del carrito</h2>
        <div className="mw-checkout-totals" aria-live="polite">
          <div className="mw-checkout-total-row">
            <span>Subtotal</span>
            <strong>{hasUnavailableItems ? "Pendiente de revisión" : formatCurrency(subtotal)}</strong>
          </div>
          {checkoutQuote !== null ? (
            <>
              <div className="mw-checkout-total-row">
                <span>Envío</span>
                <strong>
                  {checkoutQuote.shipping_cost === 0
                    ? "GRATIS"
                    : formatCurrency(checkoutQuote.shipping_cost)}
                </strong>
              </div>
              <div className="mw-checkout-total-row mw-checkout-total-row--final">
                <span>Total</span>
                <strong>{formatCurrency(checkoutQuote.total_amount)}</strong>
              </div>
            </>
          ) : (
            <div>
              <p>Envío calculado en el checkout.</p>
              <p>Total calculado en el checkout.</p>
            </div>
          )}
        </div>
        {deliveryEstimate}
        {hasUnavailableItems ? (
          <p className="mw-alert" role="alert">
            Elimina los productos no disponibles antes de continuar.
          </p>
        ) : null}
        <div className="mw-cart-summary__actions">
          {checkoutQuote !== null ? (
            <button
              className="mw-button mw-cart-budget-download"
              disabled={isDownloadingBudget}
              onClick={handleDownloadBudget}
              type="button"
            >
              <svg aria-hidden="true" focusable="false" viewBox="0 0 24 24">
                <path d="M12 3v11m0 0 4-4m-4 4-4-4M5 19h14" />
              </svg>
              {isDownloadingBudget ? "Generando presupuesto..." : "Descargar presupuesto en PDF"}
            </button>
          ) : null}
          {isBusy || hasUnavailableItems ? (
            <button className="mw-button mw-button--primary" disabled type="button">
              {hasUnavailableItems ? "Revisa el carrito" : "Preparando checkout"}
            </button>
          ) : (
            <Link className="mw-button mw-button--primary" href="/cart?step=details">
              Continuar
            </Link>
          )}
          <Link className="mw-button mw-button--secondary" href="/rejas-para-ventanas">
            Seguir comprando
          </Link>
        </div>
      </aside>
    </section>
  );
}

function CartState({
  title,
  description,
  children
}: {
  title: string;
  description: string;
  children?: ReactNode;
}) {
  return (
    <section className="mw-cart-state">
      <p className="mw-eyebrow">Carrito</p>
      <h2 className="mw-title mw-title--compact">{title}</h2>
      <p className="mw-lead">{description}</p>
      {children ? <div className="mw-actions">{children}</div> : null}
    </section>
  );
}
