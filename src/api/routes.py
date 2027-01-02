from flask import request, jsonify, Blueprint, send_file, send_from_directory, current_app, abort, Response
from flask_jwt_extended import decode_token, get_jwt, jwt_required
from api.models import db, Users, ExternalIdentity, Products, ProductImages, Categories, Subcategories, Orders, CheckoutSessions, OrderDetails, Favorites, Cart, Posts, Comments, Invoices, DeliveryEstimateConfig, AccountingEntry, DesignRequest, DesignRequestItem, DesignDeliverable
from api.utils import (
    DEFAULT_CONFIGURATOR_SCREW_OPTION,
    build_configured_reja_quote,
    format_screw_configuration,
    resolve_screw_configuration,
    send_email,
    serialize_configurator_configuration,
)
from api.jwt_utils import create_user_access_token, get_current_user_context as get_jwt_identity
from api.customer_cookie_auth import clear_customer_access_cookie, maybe_set_login_cookie, set_customer_access_cookie
from api.paint_auto_consumption import process_paint_consumption
from api.google_identity import GoogleIdentityError, verify_google_identity
from sqlalchemy.exc import SQLAlchemyError
import bcrypt
from datetime import datetime, timezone, date
import os
import tempfile
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from werkzeug.utils import secure_filename
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle, Paragraph, Frame
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import cm
from reportlab.lib.styles import getSampleStyleSheet
from sqlalchemy import case, func, or_
from sqlalchemy.orm import joinedload, selectinload
from flask_mail import Message
from dotenv import load_dotenv
from api.exceptions import APIException
from api.utils import mail
from sqlalchemy.exc import IntegrityError
import logging
from html import escape
from datetime import timedelta
import requests
import uuid
from urllib.parse import urljoin
import hashlib
from api.email_routes import (
    OrderUpdateEmailChange,
    get_admin_recipients,
    send_email,
    send_order_update_email,
)
from api.checkout_service import (
    build_checkout_quote,
    build_product_configuration_quote,
)
from api.design_service import (
    SERVICE_LINE_TYPE,
    DesignServiceError,
    build_design_checkout_quote,
    build_design_service_quote,
    create_design_request,
    mark_design_request_paid,
    prepare_design_checkout_session,
    assert_order_accepts_physical_detail,
    is_design_service_only_order,
    order_contains_design_service,
)
from api.design_result_service import (
    design_result_download_filename,
    is_design_result_available,
)
from api.private_object_storage import (
    PrivateObjectStorageConfigurationError,
    PrivateObjectStorageOperationError,
    get_private_object_storage,
)
from api.public_rate_limiter import SlidingWindowRateLimiter
from api.cart_budget_pdf_service import CartBudgetPdfError, render_cart_budget_pdf
from api.product_lifecycle import (
    ensure_product_available_for_sale,
    publicly_accessible_products_query,
    publicly_discoverable_products_query,
    resolve_publicly_accessible_product_by_slugs,
)
from api.checkout_cart_cleanup import cleanup_cart_lines_from_checkout_quote
from api.order_integrity import normalize_order_status, order_has_locked_economics
from api.cart_price_service import cart_price_projection, acknowledge_cart_prices
from api.cart_reminder_service import _current_cart_line_total
from api.delivery_estimate_service import (
    DeliveryCalendarUnavailable, active_delivery_config, estimate_with_calendar,
)
from api.order_delivery_estimate_service import (
    CheckoutDeliveryUnavailable, checkout_delivery_dates, prepare_checkout_delivery,
    record_delivery_date_change,
)
from api.checkout_payment_security import (
    build_stripe_checkout_metadata,
    complete_paypal_capture_details,
    is_modifiable_stripe_checkout_session,
    paypal_capture_matches_quote,
    stripe_payment_matches_quote,
)
from api.checkout_analytics import (
    CheckoutAnalyticsSnapshotError,
    build_confirmed_purchase_payload,
)
from api.customer_order_serializers import (
    serialize_customer_order_detail,
    serialize_customer_order_summary,
)
from api.customer_snapshot import (
    CustomerSnapshotValidationError,
    extract_customer_snapshot as _extract_customer_snapshot,
    merge_customer_snapshots as _merge_customer_snapshot,
)
from api.customer_profile import (
    normalize_customer_profile_update,
    serialize_customer_profile,
)
from api.credential_security import (
    CredentialRateLimitUnavailable,
    release_successful_attempt,
    replace_password_if_version,
    reserve_password_attempt,
    valid_new_password,
)
from api.payment_amounts import PaymentAmountValidationError, validate_payment_amount
from api.confirmed_order_context_service import build_web_checkout_confirmation_input
from api.order_creation_service import (
    assert_homogeneous_order_details as _assert_homogeneous_order_details,
    build_customer_context as _build_customer_context,
    build_order_details_from_checkout_quote as _build_order_details_from_checkout_quote,
    create_order_from_confirmed_input,
    get_customer_value as _get_customer_value,
)
from api.order_confirmation_email_service import send_order_confirmation_email
from api.transactional_email_renderer import render_account_welcome_email
from api.post_order_invoice_hook import handle_post_order_invoice_workflow
from api.original_invoice_renderer import render_original_order_invoice_pdf
from api.invoice_admin_helpers import (
    build_invoice_issuer_from_config as _build_invoice_issuer_from_config,
    invoice_admin_actor_from_jwt as _invoice_admin_actor,
    select_invoice_confirmation_context_for_invoice as _select_invoice_confirmation_context_for_invoice,
)
from api.invoice_pdf_download_service import (
    InvoicePdfDownloadFileMissing,
    InvoicePdfDownloadInvalidPath,
    InvoicePdfDownloadUnavailable,
    resolve_invoice_pdf_download,
)
from api.work_order_service import generate_work_order_pdf
from api.invoice_issue_service import InvoiceIssueError, InvoiceNumberError, issue_invoice_for_order
from api.invoice_pdf_service import (
    InvoicePdfIntegrityError,
    InvoicePdfSnapshotMissing,
    InvoicePdfUnsupportedSchema,
    InvoicePdfWriteError,
    generate_invoice_pdf,
)
from api.invoice_accounting_service import (
    ENTRY_TYPE_SALE,
    AccountingEntryIntegrityError,
    AccountingEntryUnsupportedSchema,
    AccountingEntryValidationError,
    create_accounting_entry,
)
from api.accounting_excel_service import AccountingExcelExportError, export_sales_accounting_entries
from api.flask_mail_invoice_adapter import FlaskMailInvoiceAdapter, FlaskMailInvoiceAdapterError
from api.invoice_email_service import (
    EMAIL_STATUS_FAILED,
    InvoiceEmailIntegrityError,
    InvoiceEmailPdfMissing,
    InvoiceEmailRecipientMissing,
    InvoiceEmailSendError,
    InvoiceEmailSnapshotMissing,
    InvoiceEmailUnsupportedSchema,
    send_invoice_email as send_invoice_email_v2,
)
from api.invoice_snapshot_builder import InvoiceSnapshotValidationError
from api.invoice_workflow_service import (
    InvoiceWorkflowConfigurationError,
    run_invoice_workflow_for_order,
)


logger = logging.getLogger(__name__)

DESIGN_QUOTE_RATE_LIMIT_REQUESTS = 30
DESIGN_QUOTE_RATE_LIMIT_WINDOW_SECONDS = 60
DESIGN_QUOTE_GLOBAL_RATE_LIMIT_REQUESTS = 300
_design_quote_rate_limiter = SlidingWindowRateLimiter(
    requests=DESIGN_QUOTE_RATE_LIMIT_REQUESTS,
    window_seconds=DESIGN_QUOTE_RATE_LIMIT_WINDOW_SECONDS,
    global_requests=DESIGN_QUOTE_GLOBAL_RATE_LIMIT_REQUESTS,
)

api = Blueprint('api', __name__)

PAYMENT_AMOUNT_NOT_SUPPORTED_RESPONSE = {
    "error": "El importe final no puede procesarse con este método de pago. Revisa el carrito o el código de descuento.",
    "code": "PAYMENT_AMOUNT_NOT_SUPPORTED"
}

ALLOWED_ACCOUNTING_EXPORT_QUERY_PARAMS = {"date_from", "date_to"}

load_dotenv()


def _customer_snapshot_validation_response(error):
    return jsonify(error.to_dict()), 400


def _order_update_email_change(
    *,
    old_order_status,
    old_estimated_delivery_at,
    old_estimated_delivery_note,
    order,
):
    return OrderUpdateEmailChange(
        old_order_status=old_order_status,
        new_order_status=order.order_status,
        old_estimated_delivery_at=old_estimated_delivery_at,
        new_estimated_delivery_at=order.estimated_delivery_at,
        old_estimated_delivery_note=old_estimated_delivery_note,
        new_estimated_delivery_note=order.estimated_delivery_note,
    )


def _send_order_update_email_post_commit(*, order, change):
    try:
        send_order_update_email(
            order=order,
            change=change,
            logger=logger,
        )
    except Exception:
        logger.exception(
            "Order update email dispatch failed after commit order_id=%s",
            order.id,
        )


def _extract_design_customer_snapshot(payload, current_user):
    """Validate fiscal data for a digital purchase without inventing shipping."""
    snapshot = _extract_customer_snapshot(
        payload,
        require_checkout_fields=True,
        fallback_snapshot={"email": current_user.get("email")},
    )
    for field in (
        "shipping_address",
        "shipping_postal_code",
        "shipping_city",
        "shipping_province",
        "shipping_country_code",
    ):
        snapshot.pop(field, None)
    return snapshot


def _get_owned_design_request_for_payment(current_user, design_request_id):
    design_request = db.session.get(DesignRequest, design_request_id)
    # build_design_checkout_quote owns the state and ownership validation.
    build_design_checkout_quote(
        design_request=design_request,
        user_id=current_user["user_id"],
    )
    return design_request


def _split_invoice_client_name(client_name):
    normalized_name = (client_name or "").strip()
    if not normalized_name:
        return "", ""

    parts = normalized_name.split()
    if len(parts) == 1:
        return parts[0], ""

    return parts[0], " ".join(parts[1:])


def _display_invoice_product_name(detail):
    if not isinstance(detail, dict):
        return "Desconocido"

    for key in ("product_name", "producto_nombre", "product", "name", "nombre"):
        value = detail.get(key)
        if value:
            return str(value)

    product_id = detail.get("product_id") or detail.get("producto_id")
    if product_id:
        product = Products.query.get(product_id)
        if product and product.nombre:
            return product.nombre

    return "Desconocido"


def _build_original_invoice_order_details(invoice):
    raw_details = invoice.order_details if isinstance(invoice.order_details, list) else []
    prepared_details = []

    for detail in raw_details:
        if not isinstance(detail, dict):
            continue

        normalized = dict(detail)
        normalized["product_name"] = _display_invoice_product_name(detail)
        prepared_details.append(normalized)

    return prepared_details


def _resolve_invoice_discount_percent(invoice):
    checkout_session = getattr(invoice.order, "checkout_session", None) if invoice.order else None
    quote_snapshot = getattr(checkout_session, "quote_snapshot", None) or {}

    try:
        return float(quote_snapshot.get("discount_percent") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _build_original_invoice_render_kwargs(invoice):
    prepared_order_details = _build_original_invoice_order_details(invoice)
    first_detail = prepared_order_details[0] if prepared_order_details else {}
    firstname, lastname = _split_invoice_client_name(invoice.client_name)

    shipping_cost = 0.0
    if invoice.order and invoice.order.shipping_cost is not None:
        shipping_cost = float(invoice.order.shipping_cost or 0.0)
    elif prepared_order_details:
        shipping_cost = float(first_detail.get("shipping_cost") or 0.0)

    return {
        "invoice_number": invoice.invoice_number,
        "customer_firstname": firstname,
        "customer_lastname": lastname,
        "customer_phone": invoice.client_phone or "",
        "customer_billing_address": invoice.client_address or first_detail.get("billing_address") or "",
        "customer_billing_city": first_detail.get("billing_city") or "",
        "customer_billing_postal_code": first_detail.get("billing_postal_code") or "",
        "customer_cif": invoice.client_cif or "",
        "customer_shipping_address": first_detail.get("shipping_address") or "",
        "customer_shipping_city": first_detail.get("shipping_city") or "",
        "customer_shipping_postal_code": first_detail.get("shipping_postal_code") or "",
        "order_details": prepared_order_details,
        "total_amount": float(invoice.amount or 0.0),
        "shipping_cost": shipping_cost,
        "discount_value": float(invoice.order.discount_value or 0.0) if invoice.order else 0.0,
        "discount_code": invoice.order.discount_code if invoice.order else None,
        "discount_percent": _resolve_invoice_discount_percent(invoice),
        "issue_date": invoice.created_at,
    }


def _regenerate_invoice_pdf_to_storage(invoice):
    pdf_filename = f"invoice_{invoice.invoice_number}.pdf"
    file_path = os.path.join(current_app.config['INVOICE_FOLDER'], pdf_filename)
    pdf_path = f"/api/download-invoice/{pdf_filename}"

    os.makedirs(current_app.config['INVOICE_FOLDER'], exist_ok=True)

    regenerated_pdf = render_original_order_invoice_pdf(
        **_build_original_invoice_render_kwargs(invoice)
    )

    with open(file_path, "wb") as pdf_file:
        pdf_file.write(regenerated_pdf)

    if invoice.pdf_path != pdf_path:
        invoice.pdf_path = pdf_path
        db.session.commit()

    return {
        "pdf_filename": pdf_filename,
        "pdf_path": pdf_path,
        "file_path": file_path,
    }


def _serialize_admin_issued_invoice(invoice, *, already_existed):
    issued_at = invoice.issued_at.isoformat() if invoice.issued_at else None

    return {
        "id": invoice.id,
        "order_id": invoice.order_id,
        "invoice_number": invoice.invoice_number,
        "invoice_type": invoice.invoice_type,
        "issued_at": issued_at,
        "issuance_source": invoice.issuance_source,
        "invoice_snapshot_schema_version": invoice.invoice_snapshot_schema_version,
        "invoice_snapshot_hash": invoice.invoice_snapshot_hash,
        "pdf_available": bool(invoice.pdf_path),
        "already_existed": already_existed,
    }


def _invoice_pdf_file_exists(output_dir, pdf_path):
    filename = os.path.basename(pdf_path or "")
    if not filename:
        return False
    return os.path.exists(os.path.join(output_dir, filename))


def _serialize_admin_generated_invoice_pdf(invoice, result, *, generated, regenerated):
    return {
        "id": invoice.id,
        "invoice_number": invoice.invoice_number,
        "pdf_available": bool(invoice.pdf_path),
        "pdf_path": result.filename,
        "generated": generated,
        "regenerated": regenerated,
        "file_size": result.file_size,
    }


def _serialize_admin_invoice_email(invoice, result):
    sent_at = invoice.email_sent_at.isoformat() if invoice.email_sent_at else None

    return {
        "id": invoice.id,
        "invoice_number": invoice.invoice_number,
        "recipient": result.recipient,
        "email_status": invoice.email_status,
        "email_sent_at": sent_at,
        "email_attempts": invoice.email_attempts,
        "already_sent": result.already_sent,
    }


def _persist_invoice_email_failure(invoice_id, attempts_before):
    failed_invoice = Invoices.query.get(invoice_id)
    if not failed_invoice:
        return

    failed_invoice.email_status = EMAIL_STATUS_FAILED
    failed_invoice.email_attempts = int(attempts_before or 0) + 1
    failed_invoice.email_last_error = "No se pudo enviar el email de factura."
    db.session.commit()


def _accounting_amount_string(value):
    return f"{value:.2f}" if value is not None else None


def _serialize_admin_accounting_entry(entry, *, already_existed):
    invoice_date = entry.invoice_date.isoformat() if entry.invoice_date else None

    return {
        "id": entry.id,
        "invoice_id": entry.invoice_id,
        "invoice_number": entry.invoice_number,
        "entry_type": entry.entry_type,
        "status": entry.status,
        "invoice_date": invoice_date,
        "taxable_base": _accounting_amount_string(entry.taxable_base),
        "vat_amount": _accounting_amount_string(entry.vat_amount),
        "total_amount": _accounting_amount_string(entry.total_amount),
        "currency": entry.currency,
        "already_existed": already_existed,
    }


def _parse_accounting_export_date(value, field_name):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"{field_name} must use YYYY-MM-DD format") from exc


def _accounting_sales_export_filename(date_from, date_to):
    if date_from is None and date_to is None:
        return "ingresos_completo.xlsx"

    from_label = date_from.isoformat() if date_from else "inicio"
    to_label = date_to.isoformat() if date_to else "fin"
    return f"ingresos_{from_label}_{to_label}.xlsx"


def _accounting_export_folder():
    configured_folder = current_app.config.get("ACCOUNTING_EXPORT_FOLDER") or os.getenv("ACCOUNTING_EXPORT_FOLDER")
    if configured_folder:
        return configured_folder

    instance_path = getattr(current_app, "instance_path", None)
    if instance_path:
        return os.path.join(instance_path, "accounting_exports")

    return os.path.join(tempfile.gettempdir(), "metalwolft-accounting-exports")


def _format_cart_dimension(value):
    if value is None:
        return "?"

    try:
        numeric_value = float(value)
        if numeric_value.is_integer():
            return str(int(numeric_value))
        return f"{numeric_value:.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value)


def _format_cart_color_label(color_value):
    if not color_value:
        return "Sin definir"

    normalized = str(color_value).replace("_", " ").strip()
    if not normalized:
        return "Sin definir"

    return normalized[:1].upper() + normalized[1:]


def _format_cart_mounting_label(mounting_value):
    return str(mounting_value).strip() if mounting_value else "Sin especificar"


def _resolve_cart_product_image_url(cart_item, frontend_base_url):
    product = getattr(cart_item, "product", None)
    if not product:
        return None

    image_candidate = (product.imagen or "").strip() if getattr(product, "imagen", None) else ""
    if not image_candidate:
        for image in getattr(product, "images", None) or []:
            candidate = (getattr(image, "image_url", None) or "").strip()
            if candidate:
                image_candidate = candidate
                break

    if not image_candidate:
        return None

    return urljoin(f"{frontend_base_url.rstrip('/')}/", image_candidate)


def _build_cart_reminder_product_sections(cart_items, frontend_base_url):
    product_lines_text = []
    product_lines_html = []

    for item in cart_items:
        product_name = item.product.nombre if item.product and item.product.nombre else f"Producto #{item.producto_id}"
        measures = f"{_format_cart_dimension(item.alto)} x {_format_cart_dimension(item.ancho)} cm"
        mounting = _format_cart_mounting_label(item.anclaje)
        color = _format_cart_color_label(item.color)
        screws = format_screw_configuration(item.screw_length_mm, item.screw_supplement) or "Sin definir"
        quantity = int(item.quantity or 1)
        line_total = float(_current_cart_line_total(item))
        product_image_url = _resolve_cart_product_image_url(item, frontend_base_url)
        safe_product_name = escape(product_name)
        safe_measures = escape(measures)
        safe_mounting = escape(mounting)
        safe_color = escape(color)
        safe_screws = escape(screws)

        product_lines_text.append(
            f"- {product_name} | Medidas: {measures} | Anclaje: {mounting} | "
            f"Color: {color} | Tornillos: {screws} | Cantidad: {quantity} | Precio: {line_total:.2f} €"
        )

        image_cell_html = ""
        if product_image_url:
            image_cell_html = (
                f'<td style="vertical-align:top; padding-right:10px; width:120px;">'
                f'<img src="{escape(product_image_url)}" alt="{safe_product_name}" width="120" '
                'style="display:block; width:100%; max-width:120px; height:auto; '
                'border-radius:12px;"></td>'
            )

        product_lines_html.append(
            f"""
            <tr>
                <td style="padding:12px 0; border-bottom: 1px solid #eceff3;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                        <tr>
                            {image_cell_html}
                            <td style="vertical-align:top; font-family:Arial,Helvetica,sans-serif; font-size:14px; line-height:1.5; color:#374151;">
                                <div style="font-size:17px; font-weight:700; line-height:1.4; margin-bottom:8px;">{safe_product_name}</div>
                                <div style="font-size:14px; line-height:1.5; color:#374151;">
                                    <div><strong>Medidas:</strong> {safe_measures}</div>
                                    <div><strong>Anclaje:</strong> {safe_mounting}</div>
                                    <div><strong>Color:</strong> {safe_color}</div>
                                    <div><strong>Tornillos:</strong> {safe_screws}</div>
                                    <div><strong>Cantidad:</strong> {quantity}</div>
                                    <div><strong>Precio:</strong> {line_total:.2f} €</div>
                                </div>
                            </td>
                        </tr>
                    </table>
                </td>
            </tr>
            """
        )

    return product_lines_text, product_lines_html


def _build_cart_reminder_email_payload(user, cart_items, cart_url):
    customer_name = (user.firstname or "").strip() or "cliente"
    subject = "¿Quieres terminar tu pedido en Metal Wolft?"
    frontend_base_url = cart_url.rsplit("/cart", 1)[0] if "/cart" in cart_url else cart_url.rstrip("/")
    product_lines_text = []
    product_lines_html = []

    for item in cart_items:
        product_name = item.product.nombre if item.product and item.product.nombre else f"Producto #{item.producto_id}"
        measures = f"{_format_cart_dimension(item.alto)} x {_format_cart_dimension(item.ancho)} cm"
        mounting = _format_cart_mounting_label(item.anclaje)
        color = _format_cart_color_label(item.color)
        screws = format_screw_configuration(item.screw_length_mm, item.screw_supplement) or "Sin definir"
        quantity = int(item.quantity or 1)
        line_total = float(_current_cart_line_total(item))
        product_image_url = _resolve_cart_product_image_url(item, frontend_base_url)
        safe_product_name = escape(product_name)
        safe_measures = escape(measures)
        safe_mounting = escape(mounting)
        safe_color = escape(color)

        product_lines_text.append(
            f"- {product_name} | Medidas: {measures} | Anclaje: {mounting} | "
            f"Color: {color} | Tornillos: {screws} | Cantidad: {quantity} | Precio: {line_total:.2f} €"
        )

        product_lines_html.append(
            "<li>"
            f"<strong>{escape(product_name)}</strong><br>"
            f"Medidas: {escape(measures)}<br>"
            f"Anclaje: {escape(mounting)}<br>"
            f"Color: {escape(color)}<br>"
            f"Tornillos: {escape(screws)}<br>"
            f"Cantidad: {quantity}<br>"
            f"Precio: {line_total:.2f} €"
            "</li>"
        )

    body = (
        f"Hola {customer_name},\n\n"
        "Hemos visto que dejaste algunos productos configurados en tu carrito.\n\n"
        "Resumen del carrito:\n"
        f"{chr(10).join(product_lines_text)}\n\n"
        f"Puedes volver a tu carrito desde aquí: {cart_url}\n\n"
        "Si tienes dudas con medidas o instalación, puedes responder a este correo.\n\n"
        "Gracias,\n"
        "Metal Wolft"
    )

    html = f"""
    <p>Hola {escape(customer_name)},</p>
    <p>Hemos visto que dejaste algunos productos configurados en tu carrito.</p>
    <p><strong>Resumen del carrito:</strong></p>
    <ul>
        {''.join(product_lines_html)}
    </ul>
    <p>Puedes volver a tu carrito desde aquí:
        <a href="{escape(cart_url)}">{escape(cart_url)}</a>
    </p>
    <p>Si tienes dudas con medidas o instalación, puedes responder a este correo.</p>
    <p>Gracias,<br>Metal Wolft</p>
    """

    subject = "¿Quieres terminar tu pedido en Metal Wolft?"
    product_lines_text, product_lines_html = _build_cart_reminder_product_sections(cart_items, frontend_base_url)
    body = (
        f"Hola {customer_name},\n\n"
        "Hemos visto que dejaste algunos productos configurados en tu carrito.\n\n"
        "Resumen del carrito:\n"
        f"{chr(10).join(product_lines_text)}\n\n"
        f"Puedes volver a tu carrito desde aquí: {cart_url}\n\n"
        "Si tienes dudas con medidas o instalación, puedes responder a este correo.\n\n"
        "Recibes este correo porque tienes una cuenta en Metal Wolft o has configurado productos en nuestro sitio.\n"
        "Puedes solicitar la eliminación de tus datos o dejar de recibir comunicaciones respondiendo a este email.\n\n"
        "Gracias,\n"
        "Metal Wolft"
    )

    html = f"""
    <div style="margin:0; padding:24px 0; background:#f4f6f8;">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
            <tr>
                <td align="center">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:680px; background:#ffffff; border-radius:20px; overflow:hidden;">
                        <tr>
                            <td style="padding:36px 32px 18px; font-family:Arial,Helvetica,sans-serif; color:#111827;">
                                <div style="font-size:28px; font-weight:700; line-height:1.2; margin-bottom:14px;">Tu carrito sigue listo</div>
                                <p style="margin:0 0 14px; font-size:16px; line-height:1.7;">Hola {escape(customer_name)},</p>
                                <p style="margin:0; font-size:16px; line-height:1.7; color:#374151;">
                                    Hemos visto que dejaste algunos productos configurados en tu carrito.
                                </p>
                            </td>
                        </tr>
                        <tr>
                            <td style="padding:0 32px 10px; font-family:Arial,Helvetica,sans-serif; color:#111827;">
                                <div style="font-size:18px; font-weight:700; margin-bottom:8px;">Resumen del carrito</div>
                                <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                                    {''.join(product_lines_html)}
                                </table>
                            </td>
                        </tr>
                        <tr>
                            <td style="padding:18px 32px 0; font-family:Arial,Helvetica,sans-serif;">
                                <a
                                    href="{escape(cart_url)}"
                                    style="display:inline-block; background:#ff324d; color:#ffffff; text-decoration:none; font-size:16px; font-weight:700; padding:14px 24px; border-radius:999px;"
                                >
                                    Volver a mi carrito
                                </a>
                            </td>
                        </tr>
                        <tr>
                            <td style="padding:20px 32px 0; font-family:Arial,Helvetica,sans-serif; color:#374151;">
                                <p style="margin:0; font-size:15px; line-height:1.7;">
                                    Si tienes dudas con medidas o instalación, puedes responder a este correo.
                                </p>
                            </td>
                        </tr>
                        <tr>
                            <td style="padding:26px 32px 32px; font-family:Arial,Helvetica,sans-serif; color:#6b7280;">
                                <p style="margin:0 0 12px; font-size:14px; line-height:1.7;">
                                    Gracias,<br>Metal Wolft
                                </p>
                                <p style="margin:0; font-size:12px; line-height:1.7; color:#9ca3af;">
                                    Recibes este correo porque tienes una cuenta en Metal Wolft o has configurado productos en nuestro sitio.
                                    Puedes solicitar la eliminación de tus datos o dejar de recibir comunicaciones respondiendo a este email.
                                </p>
                            </td>
                        </tr>
                    </table>
                </td>
            </tr>
        </table>
    </div>
    """

    return {
        "subject": subject,
        "body": body,
        "html": html
    }


def _serialize_user_for_admin(user):
    serialized_user = user.serialize()
    active_cart_count = len(user.cart_items or [])
    serialized_user["has_active_cart"] = active_cart_count > 0
    serialized_user["cart_item_count"] = active_cart_count
    return serialized_user



_UNUSED_LEGACY_REDIRECT_MAP = {
    "/rejas/rejas-para-ventanas-pittsburgh": "/rejas-para-ventanas",
    "/rejas/rejas-para-ventanas-livingston": "/rejas-para-ventanas",
    "/rejas/rejas-para-ventanas-delhi": "/rejas-para-ventanas",
    "/rejas/rejas-para-ventanas-lancaster": "/rejas-para-ventanas",
    "/puertas-correderas/puerta-corredera-perth": "/puertas-correderas-metalicas",
    "/puertas-correderas/puerta-corredera-adelaida": "/puertas-correderas-metalicas",
    "/puertas-correderas/puerta-corredera-canberra": "/puertas-correderas-metalicas",
    "/puertas-correderas-interiores": "/puertas-correderas-metalicas",
    "/puertas-correderas-exteriores": "/puertas-correderas-metalicas",
    "/puertas-peatonales": "/puertas-peatonales-metalicas",
    "/vallados-metalicos-exteriores": "/vallados-metalicos",
    "/vallados-metalicos/vallado-metalico-geelong": "/vallados-metalicos",
    "/vallados-metalicos": "/vallados-metalicos",
    "/preguntas-frecuentes": "/faq",
}

_UNUSED_LEGACY_GONE_LIST = [
    "/blog/instalation-rejas-para-ventanas",
    "/index.php",
    "/blog/medir_hueco_rejas_para_ventanas.php",
    "/blog/medir-hueco-rejas-para-ventanas.php",
    "/blog/instalation-rejas-para-ventanas.php",
    "/rejas-para-ventanas.php",
    "/blog/blog-metal-wolft.php",
    "/",
    "/vallados-metalicos",
    "/puertas-correderas/puerta-corredera-adelaida",
    "/puertas-correderas/puerta-corredera-canberra",
    "/rejas/rejas-para-ventanas-delhi",
    "/rejas/rejas-para-ventanas-lancaster",
    "/puertas-peatonales",
    "/preguntas-frecuentes",
    "/vallados-metalicos/vallado-metalico-geelong",
]


# legacy public routing now lives in src/legacy_public_routes.py
def _unused_legacy_public_routing_definition():
    return None
    if request.path in gone_list:
        return "Página obsoleta", 410


def _get_checkout_raw_products(current_user, data):
    raw_products = data.get('products')
    if raw_products is None:
        cart_items = Cart.query.filter_by(usuario_id=current_user['user_id']).all()
        raw_products = [item.serialize() for item in cart_items]
    return raw_products


def _build_checkout_quote_from_request(current_user, data):
    raw_products = _get_checkout_raw_products(current_user, data)
    return build_checkout_quote(
        raw_products=raw_products,
        discount_code=data.get('discount_code'),
        requested_discount_percent=data.get('discount_percent'),
        frontend_total=data.get('total_amount'),
        frontend_shipping_cost=data.get('shipping_cost')
    )


def _to_optional_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_discount_code(value):
    if not isinstance(value, str):
        return None
    normalized = value.strip().upper()
    return normalized or None


def _checkout_line_key(item):
    product_id = item.get("producto_id")
    if product_id is None:
        product_id = item.get("product_id")

    return (
        product_id,
        _to_optional_float(item.get("alto")),
        _to_optional_float(item.get("ancho")),
        item.get("anclaje"),
        item.get("color"),
        item.get("screw_option") or DEFAULT_CONFIGURATOR_SCREW_OPTION,
    )


def _build_checkout_comparison_from_request(checkout_quote, data):
    frontend_total = _to_optional_float(data.get('total_amount'))
    backend_total = _to_optional_float(checkout_quote.get('total_amount'))
    frontend_shipping = _to_optional_float(data.get('shipping_cost'))
    backend_shipping = _to_optional_float(checkout_quote.get('shipping_cost'))
    frontend_discount_percent = _to_optional_float(data.get('discount_percent')) or 0.0
    backend_discount_percent = _to_optional_float(checkout_quote.get('discount_percent')) or 0.0
    frontend_discount_code = _normalize_discount_code(data.get('discount_code'))
    backend_discount_code = checkout_quote.get('discount_code')

    total_difference = None
    shipping_difference = None

    if frontend_total is not None and backend_total is not None:
        total_difference = round(frontend_total - backend_total, 2)

    if frontend_shipping is not None and backend_shipping is not None:
        shipping_difference = round(frontend_shipping - backend_shipping, 2)

    line_differences = []
    snapshot_lines = checkout_quote.get("lines") or []
    frontend_lines = data.get("products") or []
    snapshot_lines_by_key = {
        _checkout_line_key(line): line for line in snapshot_lines
    }

    for frontend_line in frontend_lines:
        snapshot_line = snapshot_lines_by_key.get(_checkout_line_key(frontend_line))
        if not snapshot_line:
            continue

        frontend_unit_price = _to_optional_float(frontend_line.get("precio_total"))
        backend_unit_price = _to_optional_float(snapshot_line.get("unit_price"))
        if (
            frontend_unit_price is not None and
            backend_unit_price is not None and
            abs(frontend_unit_price - backend_unit_price) >= 0.01
        ):
            line_differences.append({
                "product_id": snapshot_line.get("product_id"),
                "frontend_unit_price": frontend_unit_price,
                "backend_unit_price": backend_unit_price,
                "difference": round(frontend_unit_price - backend_unit_price, 2)
            })

    comparison = {
        "frontend_total": frontend_total,
        "backend_total": backend_total,
        "total_difference": total_difference,
        "frontend_shipping_cost": frontend_shipping,
        "backend_shipping_cost": backend_shipping,
        "shipping_difference": shipping_difference,
        "frontend_discount_code": frontend_discount_code,
        "backend_discount_code": backend_discount_code,
        "frontend_discount_percent": frontend_discount_percent,
        "backend_discount_percent": backend_discount_percent,
        "line_differences": line_differences,
    }
    comparison["has_difference"] = any([
        total_difference is not None and abs(total_difference) >= 0.01,
        shipping_difference is not None and abs(shipping_difference) >= 0.01,
        abs(frontend_discount_percent - backend_discount_percent) >= 0.01,
        frontend_discount_code != backend_discount_code,
        bool(line_differences),
    ])
    return comparison


def _normalize_checkout_session_status(provider_status, payment_provider="stripe"):
    if payment_provider == "stripe":
        if provider_status == "succeeded":
            return "paid"
        if provider_status in ("processing", "requires_capture"):
            return "processing"
        if provider_status == "requires_payment_method":
            return "payment_failed"
        if provider_status == "canceled":
            return "canceled"
        return "pending_payment"

    normalized_status = str(provider_status or "").upper()
    if normalized_status in ("COMPLETED", "SUCCEEDED", "PAID"):
        return "paid"
    if normalized_status in ("PENDING", "PROCESSING", "APPROVED"):
        return "processing"
    if normalized_status in ("FAILED", "DECLINED", "DENIED"):
        return "payment_failed"
    if normalized_status in ("VOIDED", "CANCELED", "CANCELLED"):
        return "canceled"
    return "pending_payment"


def _generate_public_checkout_token():
    for _ in range(5):
        token = CheckoutSessions.generate_public_checkout_token()
        if not CheckoutSessions.query.filter_by(public_checkout_token=token).first():
            return token
    raise ValueError("Unable to generate a unique public checkout token.")


def _upsert_checkout_session(current_user, intent, existing_intent_id, idempotency_key, checkout_quote, customer_snapshot, payment_provider="stripe", delivery_estimate=None):
    checkout_session = None

    if existing_intent_id and payment_provider == "stripe":
        checkout_session = CheckoutSessions.query.filter_by(
            payment_intent_id=existing_intent_id,
            user_id=current_user['user_id']
        ).first()

    if not checkout_session and payment_provider == "stripe":
        checkout_session = CheckoutSessions.query.filter_by(
            payment_intent_id=intent["id"],
            user_id=current_user['user_id']
        ).first()

    if not checkout_session:
        checkout_session = CheckoutSessions(
            user_id=current_user['user_id'],
            payment_intent_id=intent["id"] if payment_provider == "stripe" else None,
            public_checkout_token=_generate_public_checkout_token()
        )
        db.session.add(checkout_session)

    if checkout_session.order_id:
        return checkout_session

    if payment_provider == "stripe":
        checkout_session.payment_intent_id = intent["id"]
    if not checkout_session.public_checkout_token:
        checkout_session.public_checkout_token = _generate_public_checkout_token()
    checkout_session.payment_provider = payment_provider
    checkout_session.provider_status = intent.get("status")
    checkout_session.idempotency_key = idempotency_key
    checkout_session.status = _normalize_checkout_session_status(
        intent.get("status"),
        payment_provider=payment_provider
    )
    checkout_session.subtotal = float(checkout_quote["subtotal"])
    checkout_session.shipping_cost = float(checkout_quote["shipping_cost"])
    checkout_session.discount_code = checkout_quote.get("discount_code")
    checkout_session.discount_percent = float(checkout_quote.get("discount_percent") or 0.0)
    checkout_session.discount_amount = float(checkout_quote.get("discount_amount") or 0.0)
    checkout_session.total_amount = float(checkout_quote["total_amount"])
    checkout_session.quote_snapshot = checkout_quote
    checkout_session.delivery_estimate_snapshot = delivery_estimate
    if customer_snapshot:
        checkout_session.customer_snapshot = _merge_customer_snapshot(
            checkout_session.customer_snapshot,
            customer_snapshot,
        )

    return checkout_session


def _get_checkout_session_by_payment_intent(payment_intent_id, user_id=None, for_update=False):
    if not payment_intent_id:
        return None

    query = CheckoutSessions.query.filter_by(payment_intent_id=payment_intent_id)
    if user_id is not None:
        query = query.filter_by(user_id=user_id)
    if for_update:
        query = query.with_for_update()
    return query.first()


def _get_checkout_session_by_public_token(public_checkout_token, user_id=None, for_update=False):
    if not public_checkout_token:
        return None

    query = CheckoutSessions.query.filter_by(public_checkout_token=public_checkout_token)
    if user_id is not None:
        query = query.filter_by(user_id=user_id)
    if for_update:
        query = query.with_for_update()
    return query.first()


def _get_checkout_session_by_provider_order_id(provider_order_id, user_id=None, for_update=False):
    if not provider_order_id:
        return None

    query = CheckoutSessions.query.filter_by(provider_order_id=provider_order_id)
    if user_id is not None:
        query = query.filter_by(user_id=user_id)
    if for_update:
        query = query.with_for_update()
    return query.first()


def _get_checkout_session_by_provider_capture_id(provider_capture_id, user_id=None, for_update=False):
    if not provider_capture_id:
        return None

    query = CheckoutSessions.query.filter_by(provider_capture_id=provider_capture_id)
    if user_id is not None:
        query = query.filter_by(user_id=user_id)
    if for_update:
        query = query.with_for_update()
    return query.first()


def _get_paypal_api_base_url():
    explicit_base_url = (os.getenv("PAYPAL_API_BASE_URL") or "").strip().rstrip("/")
    if explicit_base_url:
        return explicit_base_url

    paypal_env = (os.getenv("PAYPAL_ENV") or os.getenv("PAYPAL_MODE") or "sandbox").strip().lower()
    if paypal_env in ("live", "production", "prod"):
        return "https://api-m.paypal.com"
    return "https://api-m.sandbox.paypal.com"


def _get_paypal_access_token():
    paypal_client_id = os.getenv("PAYPAL_CLIENT_ID")
    paypal_client_secret = os.getenv("PAYPAL_CLIENT_SECRET")

    if not paypal_client_id or not paypal_client_secret:
        raise ValueError("PayPal credentials are not configured.")

    response = requests.post(
        f"{_get_paypal_api_base_url()}/v1/oauth2/token",
        data={"grant_type": "client_credentials"},
        auth=(paypal_client_id, paypal_client_secret),
        headers={
            "Accept": "application/json",
            "Accept-Language": "en_US",
        },
        timeout=20
    )

    try:
        payload = response.json()
    except ValueError:
        payload = {}

    if not response.ok or not payload.get("access_token"):
        logger.error(
            "Error obteniendo access token de PayPal: status=%s",
            response.status_code,
        )
        raise RuntimeError("Unable to authenticate with PayPal.")

    return payload["access_token"]


def _paypal_request(method, path, payload=None, request_id=None):
    access_token = _get_paypal_access_token()
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if request_id:
        headers["PayPal-Request-Id"] = request_id

    response = requests.request(
        method,
        f"{_get_paypal_api_base_url()}{path}",
        headers=headers,
        json=payload,
        timeout=30
    )

    try:
        response_payload = response.json() if response.content else {}
    except ValueError:
        response_payload = {}

    if response.status_code >= 400:
        logger.error(
            "Error en PayPal API %s %s: status=%s",
            method,
            path,
            response.status_code,
        )
        raise RuntimeError(response_payload.get("message") or "PayPal API request failed.")

    return response_payload


def _verify_paypal_webhook_signature(webhook_event):
    webhook_id = os.getenv("PAYPAL_WEBHOOK_ID")
    if not webhook_id:
        raise ValueError("PAYPAL_WEBHOOK_ID is not configured.")

    verification_payload = {
        "transmission_id": request.headers.get("PAYPAL-TRANSMISSION-ID"),
        "transmission_time": request.headers.get("PAYPAL-TRANSMISSION-TIME"),
        "cert_url": request.headers.get("PAYPAL-CERT-URL"),
        "auth_algo": request.headers.get("PAYPAL-AUTH-ALGO"),
        "transmission_sig": request.headers.get("PAYPAL-TRANSMISSION-SIG"),
        "webhook_id": webhook_id,
        "webhook_event": webhook_event,
    }

    missing_fields = [key for key, value in verification_payload.items() if not value]
    if missing_fields:
        raise ValueError(f"Missing PayPal webhook verification data: {', '.join(missing_fields)}")

    verification_response = _paypal_request(
        "POST",
        "/v1/notifications/verify-webhook-signature",
        payload=verification_payload
    )
    return verification_response.get("verification_status") == "SUCCESS"


def _build_paypal_order_request(checkout_session):
    total_amount = round(float(checkout_session.total_amount or 0.0), 2)
    return {
        "intent": "CAPTURE",
        "purchase_units": [
            {
                "reference_id": str(checkout_session.id),
                "custom_id": checkout_session.public_checkout_token,
                "description": f"MetalWolft checkout {checkout_session.public_checkout_token}",
                "amount": {
                    "currency_code": "EUR",
                    "value": f"{total_amount:.2f}"
                }
            }
        ]
    }


def _get_paypal_approve_url(paypal_response):
    for link in paypal_response.get("links") or []:
        if link.get("rel") in ("approve", "payer-action"):
            return link.get("href")
    return None


def _extract_paypal_capture(paypal_response):
    for purchase_unit in paypal_response.get("purchase_units") or []:
        payments = purchase_unit.get("payments") or {}
        captures = payments.get("captures") or []
        if captures:
            return captures[0]
    return None


def _extract_paypal_resource_details(resource):
    resource = resource or {}
    supplementary_data = resource.get("supplementary_data") or {}
    related_ids = supplementary_data.get("related_ids") or {}
    amount = resource.get("amount") or {}

    return {
        "provider_order_id": related_ids.get("order_id") or resource.get("order_id"),
        "provider_capture_id": resource.get("id"),
        "provider_status": resource.get("status"),
        "amount_value": _to_optional_float(amount.get("value")),
        "currency_code": (amount.get("currency_code") or "").upper() or None,
    }


def _paypal_resource_matches_checkout_session(checkout_session, resource_details):
    incoming_order_id = resource_details.get("provider_order_id")
    incoming_capture_id = resource_details.get("provider_capture_id")

    if (
        incoming_order_id and
        checkout_session.provider_order_id and
        checkout_session.provider_order_id != incoming_order_id
    ):
        return False, (
            f"PayPal order mismatch: incoming={incoming_order_id} "
            f"session={checkout_session.provider_order_id}"
        )

    if (
        incoming_capture_id and
        checkout_session.provider_capture_id and
        checkout_session.provider_capture_id != incoming_capture_id
    ):
        return False, (
            f"PayPal capture mismatch: incoming={incoming_capture_id} "
            f"session={checkout_session.provider_capture_id}"
        )

    return True, None


def _get_paypal_checkout_session_from_resource(resource, for_update=False):
    resource_details = _extract_paypal_resource_details(resource)
    checkout_session = None

    if resource_details["provider_order_id"]:
        checkout_session = _get_checkout_session_by_provider_order_id(
            resource_details["provider_order_id"],
            for_update=for_update
        )

    if not checkout_session and resource_details["provider_capture_id"]:
        checkout_session = _get_checkout_session_by_provider_capture_id(
            resource_details["provider_capture_id"],
            for_update=for_update
        )

    return checkout_session, resource_details


def _paypal_capture_matches_checkout_session(checkout_session, resource_details):
    if not paypal_capture_matches_quote(resource_details, checkout_session.quote_snapshot or {}):
        return False, "PayPal capture amount or currency could not be verified against the quote"
    return True, None


def _upsert_paypal_checkout_session(current_user, checkout_quote, customer_snapshot, checkout_token=None, for_update=False, delivery_estimate=None):
    checkout_session = None
    if checkout_token:
        checkout_session = _get_checkout_session_by_public_token(
            checkout_token,
            user_id=current_user['user_id'],
            for_update=for_update
        )
        if not checkout_session:
            raise ValueError("Checkout session not found.")

        if checkout_session.order_id:
            raise ValueError("Checkout session already finalized.")

        if checkout_session.payment_provider not in ("paypal", None, ""):
            raise ValueError("Checkout session belongs to a different payment provider.")
    else:
        checkout_session = CheckoutSessions(
            user_id=current_user['user_id'],
            payment_provider="paypal",
            public_checkout_token=_generate_public_checkout_token()
        )
        db.session.add(checkout_session)

    if checkout_session.status == "order_created" and checkout_session.order_id:
        raise ValueError("Checkout session already finalized.")

    checkout_session.payment_provider = "paypal"
    checkout_session.payment_intent_id = None
    if not checkout_session.public_checkout_token:
        checkout_session.public_checkout_token = _generate_public_checkout_token()
    if not checkout_session.idempotency_key:
        checkout_session.idempotency_key = str(uuid.uuid4())

    checkout_session.subtotal = float(checkout_quote["subtotal"])
    checkout_session.shipping_cost = float(checkout_quote["shipping_cost"])
    checkout_session.discount_code = checkout_quote.get("discount_code")
    checkout_session.discount_percent = float(checkout_quote.get("discount_percent") or 0.0)
    checkout_session.discount_amount = float(checkout_quote.get("discount_amount") or 0.0)
    checkout_session.total_amount = float(checkout_quote["total_amount"])
    checkout_session.quote_snapshot = checkout_quote
    checkout_session.delivery_estimate_snapshot = delivery_estimate
    if customer_snapshot:
        checkout_session.customer_snapshot = _merge_customer_snapshot(
            checkout_session.customer_snapshot,
            customer_snapshot,
        )

    return checkout_session


def _serialize_checkout_session_payment_state(checkout_session):
    return {
        "checkout_session_id": checkout_session.id,
        "checkout_session_status": checkout_session.status,
        "payment_provider": checkout_session.payment_provider,
        "payment_intent_id": checkout_session.payment_intent_id,
        "provider_order_id": checkout_session.provider_order_id,
        "provider_capture_id": checkout_session.provider_capture_id,
        "provider_status": checkout_session.provider_status,
        "public_checkout_token": checkout_session.public_checkout_token,
        "checkout_summary": checkout_session.quote_snapshot,
        "delivery_estimate": getattr(checkout_session, 'delivery_estimate_snapshot', None),
    }


def _sync_user_from_customer_context(user, customer_context):
    if not user:
        return False

    updated = False
    field_mapping = [
        ("firstname", "firstname"),
        ("lastname", "lastname"),
        ("phone", "phone"),
        ("shipping_address", "shipping_address"),
        ("shipping_city", "shipping_city"),
        ("shipping_postal_code", "shipping_postal_code"),
        ("billing_address", "billing_address"),
        ("billing_city", "billing_city"),
        ("billing_postal_code", "billing_postal_code"),
        ("CIF", "CIF"),
    ]

    for user_field, context_field in field_mapping:
        context_value = customer_context.get(context_field)
        if not getattr(user, user_field) and context_value:
            setattr(user, user_field, context_value)
            updated = True

    return updated


def _finalize_order_from_checkout_quote(user, checkout_quote, customer_snapshot, checkout_session=None):
    if checkout_session and checkout_session.order_id:
        existing_order = Orders.query.filter_by(
            id=checkout_session.order_id,
            user_id=user.id
        ).first()
        if existing_order:
            checkout_session.status = "order_created"
            return existing_order, False

        logger.warning(
            "Checkout session %s apunta a una order inexistente (%s). Se reintentará el cierre.",
            checkout_session.id,
            checkout_session.order_id
        )
        checkout_session.order_id = None

    try:
        customer_snapshot = customer_snapshot or {}
        confirmation = None
        if checkout_session:
            if customer_snapshot:
                checkout_session.customer_snapshot = customer_snapshot
            # Once payment has completed, the persisted checkout snapshots are
            # the canonical inputs for the order and its immutable context.
            checkout_quote = checkout_session.quote_snapshot or checkout_quote
            customer_snapshot = checkout_session.customer_snapshot or {}
            confirmation = build_web_checkout_confirmation_input(checkout_session)

        delivery_dates = (
            checkout_delivery_dates(getattr(checkout_session, 'delivery_estimate_snapshot', None))
            if checkout_session and checkout_quote.get('checkout_kind') != 'design_service' else None
        )
        creation = create_order_from_confirmed_input(
            db_session=db.session,
            user=user,
            quote_snapshot=checkout_quote,
            customer_snapshot=customer_snapshot,
            confirmation=confirmation,
            estimated_delivery_at=delivery_dates[2] if delivery_dates else None,
        )
        new_order = creation.order
        if delivery_dates:
            new_order.original_delivery_start_at = delivery_dates[0]
            new_order.original_delivery_end_at = delivery_dates[1]
            new_order.automatic_delivery_at = delivery_dates[2]
        customer_context = creation.customer_context

        if creation.is_design_service_checkout:
            if checkout_session and (
                checkout_session.design_request_id != creation.design_request_id
            ):
                raise ValueError("La sesión de checkout no coincide con la solicitud de diseño.")
            mark_design_request_paid(
                db_session=db.session,
                design_request_id=creation.design_request_id,
                order_id=new_order.id,
                item_order_detail_ids=creation.design_item_order_detail_ids,
            )

        if checkout_session:
            checkout_session.order_id = new_order.id
            checkout_session.status = "order_created"
            if creation.is_design_service_checkout:
                checkout_session.design_request_id = creation.design_request_id

        if (
            checkout_session
            and checkout_session.payment_provider == "stripe"
            and not creation.is_design_service_checkout
        ):
            cleanup_cart_lines_from_checkout_quote(
                db_session=db.session,
                cart_model=Cart,
                user_id=user.id,
                checkout_quote=checkout_quote,
                logger=logger
            )

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    try:
        handle_post_order_invoice_workflow(
            order=new_order,
            checkout_session=checkout_session,
            db_session=db.session,
            enabled=current_app.config.get("ENABLE_INVOICE_WORKFLOW_AFTER_CHECKOUT", False),
            issuer_factory=_build_invoice_issuer_from_config,
            invoice_output_dir=current_app.config.get("INVOICE_FOLDER") or os.getenv("INVOICE_FOLDER"),
            mailer_factory=lambda: FlaskMailInvoiceAdapter(mail),
            logger=logger,
        )
    except Exception:
        logger.exception(
            "Unexpected error running post-order invoice hook for order_id=%s",
            new_order.id,
        )

    try:
        persisted_user = Users.query.get(user.id)
        if _sync_user_from_customer_context(persisted_user, customer_context):
            db.session.commit()
            logger.info("Datos del usuario %s actualizados desde la compra", persisted_user.id)
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error al actualizar datos del usuario: {str(e)}")

    send_order_confirmation_email(
        user=user,
        order=new_order,
        checkout_quote=checkout_quote,
        customer_firstname=customer_context["firstname"],
        customer_snapshot=customer_snapshot,
        mail_username=current_app.config['MAIL_USERNAME'],
        logger=logger,
    )

    return new_order, True


@api.route('/delivery-estimate', methods=['GET'])
def get_delivery_estimate():
    try:
        config = active_delivery_config(db.session)
        if not config:
            response = jsonify({"is_active": False})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 404

        response = jsonify(config.to_dict())
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200
    except DeliveryCalendarUnavailable:
        current_app.logger.warning("delivery_calendar_unavailable")
        return jsonify({"message": "Calendario de reparto pendiente de configurar"}), 503
    except Exception as error:
        current_app.logger.error(
            "delivery_estimate_lookup_failed error_type=%s",
            type(error).__name__,
        )
        response = jsonify({"message": "Error al obtener la estimación"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 500


@api.route('/cart/delivery-estimate', methods=['GET'])
@jwt_required()
def get_cart_delivery_estimate():
    try:
        current_user = get_jwt_identity()
        config = active_delivery_config(db.session)
        if not config:
            response = jsonify({"is_active": False})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            response.headers['Cache-Control'] = 'private, no-store'
            response.headers['Vary'] = 'Authorization'
            return response, 404

        cart_items = Cart.query.filter_by(usuario_id=current_user['user_id']).all()
        estimate, assigned = estimate_with_calendar(db.session, config, cart_items, include_adjustments=True)
        response = jsonify({**estimate, 'automatic_delivery_at': assigned.isoformat()})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Vary'] = 'Authorization'
        return response, 200
    except DeliveryCalendarUnavailable:
        current_app.logger.warning("delivery_calendar_unavailable")
        response = jsonify({"message": "Calendario de reparto pendiente de configurar"})
        response.headers['Cache-Control'] = 'private, no-store'
        return response, 503
    except Exception as error:
        current_app.logger.error(
            "cart_delivery_estimate_lookup_failed error_type=%s",
            type(error).__name__,
        )
        response = jsonify({"message": "Error al obtener la estimación"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Vary'] = 'Authorization'
        return response, 500


@api.route('/create-payment-intent', methods=['POST'])
@jwt_required(locations=["cookies"])
def create_payment_intent():
    import stripe, os
    stripe.api_key = os.getenv('STRIPE_SECRET_KEY')

    try:
        current_user = get_jwt_identity()
        data = request.get_json() or {}

        # --- 1) Valores recibidos ---
        payment_method_id = data.get("payment_method_id")
        requested_existing_intent_id = data.get("payment_intent_id")
        existing_intent_id = None
        idempotency_key = data.get("idempotency_key") or str(uuid.uuid4())
        frontend_amount = data.get("amount")

        if not payment_method_id:
            return jsonify({"error": "Missing required data"}), 400

        if requested_existing_intent_id:
            reusable_checkout_session = _get_checkout_session_by_payment_intent(
                requested_existing_intent_id,
                user_id=current_user['user_id']
            )
            if is_modifiable_stripe_checkout_session(
                reusable_checkout_session,
                requested_existing_intent_id
            ):
                existing_intent_id = requested_existing_intent_id
            else:
                logger.warning(
                    "PaymentIntent reuse rejected for user_id=%s payment_intent_id=%s",
                    current_user.get("user_id"),
                    requested_existing_intent_id
                )

        quote_request_data = {
            **data,
            "products": None
        }
        checkout_quote = _build_checkout_quote_from_request(current_user, quote_request_data)
        if not checkout_quote["lines"]:
            return jsonify({"error": "Cart is empty"}), 400

        try:
            validate_payment_amount("stripe", checkout_quote["total_amount"], currency="eur")
        except PaymentAmountValidationError as e:
            logger.warning(
                "Stripe PaymentIntent rejected due to unsupported amount: %s",
                str(e)
            )
            return jsonify(PAYMENT_AMOUNT_NOT_SUPPORTED_RESPONSE), 400

        amount = int(round(checkout_quote["total_amount"] * 100))

        try:
            frontend_amount_cents = int(frontend_amount) if frontend_amount is not None else None
        except (TypeError, ValueError):
            frontend_amount_cents = None

        amount_comparison = {
            "frontend_amount_cents": frontend_amount_cents,
            "backend_amount_cents": amount,
            "has_difference": frontend_amount_cents is not None and frontend_amount_cents != amount
        }

        if amount_comparison["has_difference"]:
            logger.warning(
                "Checkout mismatch detectado en /create-payment-intent → "
                f"frontend_amount_cents={frontend_amount_cents} | "
                f"backend_amount_cents={amount} | "
                f"backend_total={checkout_quote['total_amount']:.2f} | "
                f"backend_shipping={checkout_quote['shipping_cost']:.2f} | "
                f"backend_discount_code={checkout_quote['discount_code']} | "
                f"backend_discount_percent={checkout_quote['discount_percent']}"
            )
        else:
            logger.info(
                "Checkout alineado en /create-payment-intent → "
                f"backend_amount_cents={amount} | "
                f"backend_total={checkout_quote['total_amount']:.2f}"
            )

        metadata = build_stripe_checkout_metadata(current_user["user_id"], checkout_quote)
        customer_snapshot = _extract_customer_snapshot(
            data,
            require_checkout_fields=True,
            fallback_snapshot={"email": current_user.get("email")},
        )
        delivery_estimate = prepare_checkout_delivery(db.session, current_user['user_id'], checkout_quote)
        receipt_email = customer_snapshot["email"]

        # --- 2) Si existe PaymentIntent previo, lo modificamos ---
        if existing_intent_id:
            try:
                intent = stripe.PaymentIntent.modify(
                    existing_intent_id,
                    amount=amount,
                    payment_method=payment_method_id,
                    metadata=metadata,
                    receipt_email=receipt_email
                )
            except Exception:
                # Si falla (intent cancelado, expirado o no válido), creamos uno nuevo
                intent = stripe.PaymentIntent.create(
                    amount=amount,
                    currency='eur',
                    payment_method=payment_method_id,
                    confirm=False,
                    metadata=metadata,
                    receipt_email=receipt_email,
                    idempotency_key=idempotency_key
                )
        else:
            # --- 3) Crear PaymentIntent por primera vez ---
            intent = stripe.PaymentIntent.create(
                amount=amount,
                currency='eur',
                payment_method=payment_method_id,
                confirm=False,
                metadata=metadata,
                receipt_email=receipt_email,
                idempotency_key=idempotency_key
            )

        checkout_session = _upsert_checkout_session(
            current_user=current_user,
            intent=intent,
            existing_intent_id=existing_intent_id,
            idempotency_key=idempotency_key,
            checkout_quote=checkout_quote,
            customer_snapshot=customer_snapshot,
            payment_provider="stripe",
            delivery_estimate=delivery_estimate,
        )
        db.session.commit()

        # --- 4) Devolver clientSecret y PaymentIntent completo ---
        return jsonify({
            "clientSecret": intent["client_secret"],
            "paymentIntent": intent,
            "amount_source": "backend_quote",
            "amount_used_cents": amount,
            "checkout_summary": checkout_quote,
            "amount_comparison": amount_comparison,
            "checkout_session_id": checkout_session.id,
            "checkout_session_status": checkout_session.status,
            "payment_provider": checkout_session.payment_provider,
            "provider_status": checkout_session.provider_status,
            "public_checkout_token": checkout_session.public_checkout_token,
            "delivery_estimate": getattr(checkout_session, 'delivery_estimate_snapshot', None),
        }), 200

    except CustomerSnapshotValidationError as e:
        db.session.rollback()
        return _customer_snapshot_validation_response(e)
    except (CheckoutDeliveryUnavailable, DeliveryCalendarUnavailable) as e:
        db.session.rollback()
        return jsonify({"error": str(e) if isinstance(e, CheckoutDeliveryUnavailable) else
                        "No hay un calendario de entrega confirmado. Tu carrito se conserva; inténtalo más tarde."}), 503
    except ValueError as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        db.session.rollback()
        logger.exception("Unexpected error creating Stripe PaymentIntent: %s", str(e))
        return jsonify({"error": "No hemos podido preparar el pago. Inténtalo de nuevo."}), 500


@api.route('/paypal/create-order', methods=['POST'])
@jwt_required(locations=["cookies"])
def create_paypal_order():
    current_user = get_jwt_identity()
    data = request.get_json() or {}

    try:
        checkout_token = data.get("checkout_token") or data.get("public_checkout_token")
        customer_snapshot = _extract_customer_snapshot(
            data,
            require_checkout_fields=True,
            fallback_snapshot={"email": current_user.get("email")},
        )
        existing_checkout_session = None

        logger.info(
            "PayPal create-order solicitado por user_id=%s checkout_token=%s",
            current_user.get("user_id"),
            checkout_token
        )

        if checkout_token:
            existing_checkout_session = _get_checkout_session_by_public_token(
                checkout_token,
                user_id=current_user['user_id'],
                for_update=True
            )
            if not existing_checkout_session:
                logger.warning(
                    "PayPal create-order sin checkout_session para user_id=%s checkout_token=%s",
                    current_user.get("user_id"),
                    checkout_token
                )
                return jsonify({"error": "Checkout session not found."}), 404

            if existing_checkout_session.order_id:
                logger.info(
                    "PayPal create-order idempotente/finalizado para checkout_session=%s order_id=%s",
                    existing_checkout_session.id,
                    existing_checkout_session.order_id
                )
                return jsonify({"error": "Checkout session already finalized."}), 409

            if existing_checkout_session.payment_provider not in ("paypal", None, ""):
                logger.warning(
                    "PayPal create-order rechazado por provider mismatch en checkout_session=%s provider=%s",
                    existing_checkout_session.id,
                    existing_checkout_session.payment_provider
                )
                return jsonify({"error": "Checkout session belongs to a different payment provider."}), 409

            existing_paypal_status = str(existing_checkout_session.provider_status or "").upper()

            if existing_checkout_session.provider_capture_id:
                if customer_snapshot:
                    existing_checkout_session.customer_snapshot = _merge_customer_snapshot(
                        existing_checkout_session.customer_snapshot,
                        customer_snapshot
                    )
                logger.info(
                    "PayPal create-order idempotente: checkout_session=%s ya tenía capture_id=%s",
                    existing_checkout_session.id,
                    existing_checkout_session.provider_capture_id
                )
                db.session.commit()
                response_payload = {
                    **_serialize_checkout_session_payment_state(existing_checkout_session),
                    "approve_url": None,
                    "provider": "paypal",
                    "created_via": "already_captured"
                }
                return jsonify(response_payload), 200

            if (
                existing_checkout_session.provider_order_id and
                existing_paypal_status not in ("VOIDED", "CANCELED", "CANCELLED", "FAILED", "DECLINED", "DENIED")
            ):
                if customer_snapshot:
                    existing_checkout_session.customer_snapshot = _merge_customer_snapshot(
                        existing_checkout_session.customer_snapshot,
                        customer_snapshot
                    )
                logger.info(
                    "PayPal create-order reutiliza provider_order_id=%s para checkout_session=%s status=%s",
                    existing_checkout_session.provider_order_id,
                    existing_checkout_session.id,
                    existing_paypal_status
                )
                db.session.commit()
                response_payload = {
                    **_serialize_checkout_session_payment_state(existing_checkout_session),
                    "approve_url": None,
                    "provider": "paypal",
                    "created_via": "existing_checkout_session"
                }
                return jsonify(response_payload), 200

        quote_request_data = {
            **data,
            "products": None
        }
        checkout_quote = _build_checkout_quote_from_request(current_user, quote_request_data)
        if not checkout_quote["lines"]:
            logger.warning(
                "PayPal create-order rechazado por carrito vacío para user_id=%s",
                current_user.get("user_id")
            )
            return jsonify({"error": "Cart is empty"}), 400
        delivery_estimate = prepare_checkout_delivery(db.session, current_user['user_id'], checkout_quote)

        try:
            validate_payment_amount("paypal", checkout_quote["total_amount"], currency="eur")
        except PaymentAmountValidationError as e:
            logger.warning(
                "PayPal create-order rejected due to unsupported amount: %s",
                str(e)
            )
            return jsonify(PAYMENT_AMOUNT_NOT_SUPPORTED_RESPONSE), 400

        checkout_session = _upsert_paypal_checkout_session(
            current_user=current_user,
            checkout_quote=checkout_quote,
            customer_snapshot=customer_snapshot,
            checkout_token=checkout_token,
            for_update=True,
            delivery_estimate=delivery_estimate,
        )

        paypal_order = _paypal_request(
            "POST",
            "/v2/checkout/orders",
            payload=_build_paypal_order_request(checkout_session),
            request_id=f"paypal-create-{checkout_session.public_checkout_token}"
        )

        checkout_session.provider_order_id = paypal_order.get("id")
        checkout_session.provider_capture_id = None
        checkout_session.provider_status = paypal_order.get("status")
        checkout_session.status = _normalize_checkout_session_status(
            checkout_session.provider_status,
            payment_provider="paypal"
        )

        logger.info(
            "PayPal create-order creado: checkout_session=%s provider_order_id=%s status=%s total=%.2f",
            checkout_session.id,
            checkout_session.provider_order_id,
            checkout_session.provider_status,
            checkout_session.total_amount
        )

        db.session.commit()

        response_payload = {
            **_serialize_checkout_session_payment_state(checkout_session),
            "approve_url": _get_paypal_approve_url(paypal_order),
            "provider": "paypal",
        }
        return jsonify(response_payload), 200

    except CustomerSnapshotValidationError as e:
        db.session.rollback()
        return _customer_snapshot_validation_response(e)
    except (CheckoutDeliveryUnavailable, DeliveryCalendarUnavailable) as e:
        db.session.rollback()
        return jsonify({"error": str(e) if isinstance(e, CheckoutDeliveryUnavailable) else
                        "No hay un calendario de entrega confirmado. Tu carrito se conserva; inténtalo más tarde."}), 503
    except ValueError as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    except RuntimeError as e:
        db.session.rollback()
        logger.exception("PayPal provider error creating order: %s", str(e))
        return jsonify({
            "error": "No se ha podido iniciar el pago con PayPal.",
            "code": "PAYPAL_ORDER_CREATION_FAILED"
        }), 502
    except Exception as e:
        db.session.rollback()
        logger.error("Error creando orden PayPal: %s", str(e))
        return jsonify({"error": "Unable to create PayPal order"}), 500


@api.route('/paypal/capture-order', methods=['POST'])
@jwt_required()
def capture_paypal_order():
    current_user = get_jwt_identity()
    data = request.get_json() or {}

    try:
        checkout_token = data.get("checkout_token") or data.get("public_checkout_token")
        provider_order_id = data.get("provider_order_id") or data.get("order_id")
        logger.info(
            "PayPal capture-order solicitado por user_id=%s checkout_token=%s provider_order_id=%s",
            current_user.get("user_id"),
            checkout_token,
            provider_order_id
        )

        if not checkout_token and not provider_order_id:
            logger.warning("PayPal capture-order sin identificador de checkout.")
            return jsonify({"error": "Missing checkout identifier."}), 400

        checkout_session = None
        if checkout_token:
            checkout_session = _get_checkout_session_by_public_token(
                checkout_token,
                user_id=current_user['user_id'],
                for_update=True
            )
        elif provider_order_id:
            checkout_session = _get_checkout_session_by_provider_order_id(
                provider_order_id,
                user_id=current_user['user_id'],
                for_update=True
            )

        if not checkout_session:
            logger.warning(
                "PayPal capture-order sin checkout_session para user_id=%s checkout_token=%s provider_order_id=%s",
                current_user.get("user_id"),
                checkout_token,
                provider_order_id
            )
            return jsonify({"error": "Checkout session not found."}), 404

        if checkout_session.payment_provider != "paypal":
            logger.warning(
                "PayPal capture-order rechazado por provider mismatch en checkout_session=%s provider=%s",
                checkout_session.id,
                checkout_session.payment_provider
            )
            return jsonify({"error": "Checkout session does not belong to PayPal."}), 409

        if checkout_session.order_id:
            if data.get("customer_data"):
                logger.warning(
                    "PayPal capture-order ignora customer_data para checkout_session=%s ya finalizada con order_id=%s",
                    checkout_session.id,
                    checkout_session.order_id,
                )
            logger.info(
                "PayPal capture-order idempotente: checkout_session=%s ya finalizada con order_id=%s",
                checkout_session.id,
                checkout_session.order_id
            )
            response_payload = {
                **_serialize_checkout_session_payment_state(checkout_session),
                "provider": "paypal",
                "message": "Checkout session already finalized."
            }
            db.session.commit()
            return jsonify(response_payload), 200

        customer_snapshot = _extract_customer_snapshot(data)
        if customer_snapshot:
            checkout_session.customer_snapshot = _merge_customer_snapshot(
                checkout_session.customer_snapshot,
                customer_snapshot,
            )

        if not checkout_session.provider_order_id:
            logger.warning(
                "PayPal capture-order rechazado: checkout_session=%s no tiene provider_order_id",
                checkout_session.id
            )
            return jsonify({"error": "PayPal order has not been created yet."}), 409

        if provider_order_id and checkout_session.provider_order_id != provider_order_id:
            logger.error(
                "PayPal capture-order con mismatch de provider_order_id en checkout_session=%s incoming=%s stored=%s",
                checkout_session.id,
                provider_order_id,
                checkout_session.provider_order_id
            )
            return jsonify({"error": "PayPal order does not match checkout session."}), 409

        if checkout_session.provider_capture_id:
            logger.info(
                "PayPal capture-order idempotente: checkout_session=%s ya tenía capture_id=%s",
                checkout_session.id,
                checkout_session.provider_capture_id
            )
            response_payload = {
                **_serialize_checkout_session_payment_state(checkout_session),
                "provider": "paypal",
                "message": "PayPal order was already captured."
            }
            db.session.commit()
            return jsonify(response_payload), 200

        paypal_capture = _paypal_request(
            "POST",
            f"/v2/checkout/orders/{checkout_session.provider_order_id}/capture",
            payload=None,
            request_id=f"paypal-capture-{checkout_session.public_checkout_token}"
        )

        capture = _extract_paypal_capture(paypal_capture)
        capture_status = (capture or {}).get("status") or paypal_capture.get("status")

        checkout_session.provider_order_id = paypal_capture.get("id") or checkout_session.provider_order_id
        checkout_session.provider_capture_id = (capture or {}).get("id") or checkout_session.provider_capture_id
        checkout_session.provider_status = capture_status
        checkout_session.status = (
            "order_created"
            if checkout_session.order_id else
            _normalize_checkout_session_status(capture_status, payment_provider="paypal")
        )

        logger.info(
            "PayPal capture-order completado: checkout_session=%s provider_order_id=%s capture_id=%s provider_status=%s",
            checkout_session.id,
            checkout_session.provider_order_id,
            checkout_session.provider_capture_id,
            checkout_session.provider_status
        )

        db.session.commit()

        response_payload = {
            **_serialize_checkout_session_payment_state(checkout_session),
            "provider": "paypal",
        }
        return jsonify(response_payload), 200

    except CustomerSnapshotValidationError as e:
        db.session.rollback()
        return _customer_snapshot_validation_response(e)
    except ValueError as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    except RuntimeError as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 502
    except Exception as e:
        db.session.rollback()
        logger.error("Error capturando orden PayPal: %s", str(e))
        return jsonify({"error": "Unable to capture PayPal order"}), 500


@api.route('/paypal/webhook', methods=['POST'])
def paypal_webhook():
    payload = request.get_json(silent=True)

    if not payload:
        return jsonify({"error": "Invalid PayPal webhook payload"}), 400

    try:
        if not _verify_paypal_webhook_signature(payload):
            logger.error("Firma de webhook PayPal no verificada correctamente.")
            return jsonify({"error": "Invalid PayPal webhook signature"}), 400
    except ValueError as e:
        logger.error("Configuración/verificación inválida de webhook PayPal: %s", str(e))
        return jsonify({"error": str(e)}), 500
    except RuntimeError as e:
        logger.error("Error verificando webhook PayPal: %s", str(e))
        return jsonify({"error": str(e)}), 502
    except Exception as e:
        logger.error("Error inesperado verificando webhook PayPal: %s", str(e))
        return jsonify({"error": "Unable to verify PayPal webhook"}), 400

    try:
        event_type = payload.get("event_type")
        resource = payload.get("resource") or {}

        logger.info(
            "Webhook PayPal recibido: event_type=%s resource_id=%s",
            event_type,
            resource.get("id")
        )

        if event_type not in (
            "PAYMENT.CAPTURE.COMPLETED",
            "PAYMENT.CAPTURE.PENDING",
            "PAYMENT.CAPTURE.DENIED",
            "PAYMENT.CAPTURE.DECLINED"
        ):
            logger.info("Webhook PayPal ignorado por tipo no gestionado: %s", event_type)
            return "", 200

        checkout_session, resource_details = _get_paypal_checkout_session_from_resource(
            resource,
            for_update=True
        )

        if not checkout_session:
            logger.warning(
                "Webhook PayPal %s recibido sin checkout_session para order_id=%s capture_id=%s",
                event_type,
                resource_details.get("provider_order_id"),
                resource_details.get("provider_capture_id")
            )
            return "", 200

        if checkout_session.payment_provider != "paypal":
            logger.error(
                "Webhook PayPal recibido para checkout_session %s ligada a provider %s",
                checkout_session.id,
                checkout_session.payment_provider
            )
            db.session.rollback()
            return "", 200

        resource_matches_session, resource_mismatch_reason = _paypal_resource_matches_checkout_session(
            checkout_session,
            resource_details
        )
        if not resource_matches_session:
            db.session.rollback()
            logger.error(
                "Webhook PayPal descartado para checkout_session %s por mismatch de IDs: %s",
                checkout_session.id,
                resource_mismatch_reason
            )
            return "", 200

        checkout_session.payment_provider = "paypal"
        checkout_session.provider_order_id = (
            resource_details.get("provider_order_id") or checkout_session.provider_order_id
        )
        checkout_session.provider_capture_id = (
            resource_details.get("provider_capture_id") or checkout_session.provider_capture_id
        )
        checkout_session.provider_status = (
            resource_details.get("provider_status") or event_type
        )

        resource_status = (resource_details.get("provider_status") or "").upper()
        is_final_capture = bool(resource.get("final_capture"))
        pending_completed_final_capture = (
            event_type == "PAYMENT.CAPTURE.PENDING" and
            resource_status == "COMPLETED" and
            is_final_capture
        )

        if event_type == "PAYMENT.CAPTURE.PENDING" and not pending_completed_final_capture:
            if checkout_session.order_id:
                checkout_session.status = "order_created"
            else:
                checkout_session.status = "processing"
            db.session.commit()
            logger.info(
                "Webhook PayPal pending ignorado para checkout_session %s: status=%s provider_status=%s final_capture=%s",
                checkout_session.id,
                checkout_session.status,
                resource_status or checkout_session.provider_status,
                is_final_capture
            )
            return "", 200

        if event_type in ("PAYMENT.CAPTURE.DENIED", "PAYMENT.CAPTURE.DECLINED"):
            if checkout_session.order_id:
                logger.error(
                    "Webhook %s recibido para checkout_session %s que ya tenía order %s",
                    event_type,
                    checkout_session.id,
                    checkout_session.order_id
                )
                checkout_session.status = "order_created"
            else:
                checkout_session.status = "payment_failed"
            db.session.commit()
            logger.info(
                "Checkout session %s marcada como %s tras %s",
                checkout_session.id,
                checkout_session.status,
                event_type
            )
            return "", 200

        resource_details = complete_paypal_capture_details(
            resource_details, checkout_session,
            lambda capture_id: _paypal_request("GET", f"/v2/payments/captures/{capture_id}"),
            _extract_paypal_resource_details,
        )
        is_valid_capture, mismatch_reason = _paypal_capture_matches_checkout_session(
            checkout_session,
            resource_details
        )
        if not is_valid_capture:
            logger.error(
                "Webhook PayPal mismatch para checkout_session %s: event_type=%s reason=%s",
                checkout_session.id,
                event_type,
                mismatch_reason
            )
            checkout_session.status = "processing"
            db.session.commit()
            logger.error(
                "Webhook PayPal no cerró checkout_session %s por mismatch: %s",
                checkout_session.id,
                mismatch_reason
            )
            return "", 200

        if checkout_session.order_id:
            existing_order = Orders.query.get(checkout_session.order_id)
            if existing_order:
                checkout_session.status = "order_created"
                db.session.commit()
                logger.info(
                    "Webhook PayPal idempotente para checkout_session %s: la order %s ya existía.",
                    checkout_session.id,
                    existing_order.id
                )
                return "", 200

            logger.warning(
                "Checkout session %s tenía order_id=%s pero la order ya no existe. Se reintentará el cierre.",
                checkout_session.id,
                checkout_session.order_id
            )
            checkout_session.order_id = None

        if not checkout_session.quote_snapshot or not checkout_session.quote_snapshot.get("lines"):
            logger.error(
                "Webhook PayPal PAYMENT.CAPTURE.COMPLETED sin snapshot válido para checkout_session %s",
                checkout_session.id
            )
            db.session.rollback()
            return "", 200

        user = checkout_session.user or Users.query.get(checkout_session.user_id)
        if not user:
            logger.error(
                "Webhook PayPal PAYMENT.CAPTURE.COMPLETED sin usuario válido para checkout_session %s",
                checkout_session.id
            )
            db.session.rollback()
            return "", 200

        checkout_session.status = "paid"
        order, created = _finalize_order_from_checkout_quote(
            user=user,
            checkout_quote=checkout_session.quote_snapshot,
            customer_snapshot=checkout_session.customer_snapshot,
            checkout_session=checkout_session
        )
        if pending_completed_final_capture:
            logger.info(
                "Webhook PayPal pending con resource.status completed finalizado: checkout_session=%s order=%s created=%s provider_order_id=%s capture_id=%s",
                checkout_session.id,
                order.id,
                created,
                checkout_session.provider_order_id,
                checkout_session.provider_capture_id
            )
        else:
            logger.info(
                "Webhook PayPal completed finalizado: checkout_session=%s order=%s created=%s provider_order_id=%s capture_id=%s",
                checkout_session.id,
                order.id,
                created,
                checkout_session.provider_order_id,
                checkout_session.provider_capture_id
            )
        logger.info(
            "Webhook PayPal %s cerró checkout_session %s → order %s (created=%s)",
            checkout_session.provider_capture_id or checkout_session.provider_order_id,
            checkout_session.id,
            order.id,
            created
        )
        return "", 200

    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error("Error de base de datos procesando webhook PayPal: %s", str(e))
        return jsonify({"error": "database error"}), 500
    except Exception as e:
        db.session.rollback()
        logger.error("Error inesperado procesando webhook PayPal: %s", str(e))
        return jsonify({"error": "unexpected error"}), 500



@api.route('/webhook', methods=['POST'])
def stripe_webhook():
    import stripe, os
    stripe.api_key = os.getenv('STRIPE_SECRET_KEY')
    payload = request.data
    sig_header = request.headers.get('stripe-signature')
    endpoint_secret = os.getenv('STRIPE_WEBHOOK_SECRET')

    if not endpoint_secret:
        logger.error("STRIPE_WEBHOOK_SECRET no está configurado.")
        return jsonify({'error': 'Webhook secret not configured'}), 500

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)
        logger.info("Webhook Stripe recibido: %s", event['type'])
    except Exception as e:
        logger.error("Error validando webhook Stripe: %s", str(e))
        return jsonify({'error': 'Invalid webhook signature'}), 400

    try:
        event_type = event['type']

        if event_type == 'payment_intent.succeeded':
            intent = event['data']['object']
            payment_intent_id = intent.get('id')

            checkout_session = _get_checkout_session_by_payment_intent(
                payment_intent_id,
                for_update=True
            )

            if not checkout_session:
                logger.warning(
                    "Webhook payment_intent.succeeded recibido sin checkout_session para %s",
                    payment_intent_id
                )
                return '', 200

            if checkout_session.order_id:
                existing_order = Orders.query.get(checkout_session.order_id)
                if existing_order:
                    checkout_session.status = "order_created"
                    db.session.commit()
                    logger.info(
                        "Webhook idempotente para %s: la order %s ya existía.",
                        payment_intent_id,
                        existing_order.id
                    )
                    return '', 200

                logger.warning(
                    "Checkout session %s tenía order_id=%s pero la order ya no existe. Se reintentará el cierre.",
                    checkout_session.id,
                    checkout_session.order_id
                )
                checkout_session.order_id = None

            if not checkout_session.quote_snapshot or not checkout_session.quote_snapshot.get("lines"):
                logger.error(
                    "Webhook payment_intent.succeeded sin snapshot válido para checkout_session %s",
                    checkout_session.id
                )
                db.session.rollback()
                return '', 200

            if not stripe_payment_matches_quote(intent, checkout_session.quote_snapshot):
                checkout_session.status = "processing"
                db.session.commit()
                logger.error(
                    "Stripe payment mismatch: checkout_session=%s payment_intent_id=%s; manual review required",
                    checkout_session.id, payment_intent_id
                )
                return '', 200

            user = checkout_session.user or Users.query.get(checkout_session.user_id)
            if not user:
                logger.error(
                    "Webhook payment_intent.succeeded sin usuario válido para checkout_session %s",
                    checkout_session.id
                )
                db.session.rollback()
                return '', 200

            checkout_session.status = "paid"
            order, created = _finalize_order_from_checkout_quote(
                user=user,
                checkout_quote=checkout_session.quote_snapshot,
                customer_snapshot=checkout_session.customer_snapshot,
                checkout_session=checkout_session
            )
            logger.info(
                "Webhook %s cerró checkout_session %s → order %s (created=%s)",
                payment_intent_id,
                checkout_session.id,
                order.id,
                created
            )

        elif event_type == 'payment_intent.payment_failed':
            intent = event['data']['object']
            payment_intent_id = intent.get('id')

            checkout_session = _get_checkout_session_by_payment_intent(
                payment_intent_id,
                for_update=True
            )

            if not checkout_session:
                logger.warning(
                    "Webhook payment_intent.payment_failed recibido sin checkout_session para %s",
                    payment_intent_id
                )
                return '', 200

            if checkout_session.order_id:
                checkout_session.status = "order_created"
            else:
                checkout_session.status = "payment_failed"

            db.session.commit()
            logger.info(
                "Checkout session %s marcada como %s tras payment_intent.payment_failed",
                checkout_session.id,
                checkout_session.status
            )

        return '', 200

    except ValueError as e:
        db.session.rollback()
        logger.error("Webhook Stripe descartado por datos inválidos: %s", str(e))
        return '', 200
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.error("Error de base de datos procesando webhook Stripe: %s", str(e))
        return jsonify({'error': 'database error'}), 500
    except Exception as e:
        db.session.rollback()
        logger.error("Error inesperado procesando webhook Stripe: %s", str(e))
        return jsonify({'error': 'unexpected error'}), 500


def _design_quote_client_key():
    client_address = (
        request.headers.get("CF-Connecting-IP")
        or request.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
        or request.remote_addr
        or "unknown"
    )
    return hashlib.sha256(client_address.encode("utf-8")).hexdigest()


@api.route('/design-requests/quote', methods=['POST'])
def quote_design_request():
    allowed, retry_after = _design_quote_rate_limiter.allow(_design_quote_client_key())
    if not allowed:
        response = jsonify({"message": "Demasiadas solicitudes de presupuesto. Inténtalo de nuevo en breve."})
        response.status_code = 429
        response.headers["Retry-After"] = str(retry_after)
        return response

    data = request.get_json(silent=True) or {}
    try:
        quote = build_design_service_quote(
            db_session=db.session,
            items=data.get("items"),
        )
        return jsonify(quote), 200
    except DesignServiceError as exc:
        logger.info("Design quote rejected reason=%s", type(exc).__name__)
        return jsonify({"message": str(exc)}), 400


@api.route('/design-requests', methods=['POST'])
@jwt_required()
def create_design_request_endpoint():
    current_user = get_jwt_identity()
    data = request.get_json(silent=True) or {}
    creation_key = request.headers.get("Idempotency-Key")
    if not isinstance(data, dict) or set(data) - {"items"}:
        return jsonify({"message": "La solicitud contiene campos no permitidos."}), 400
    try:
        result = create_design_request(
            db_session=db.session,
            user_id=current_user["user_id"],
            items=data.get("items"),
            creation_key=creation_key,
        )
        db.session.commit()
        design_request = result.design_request
        return jsonify({
            "id": design_request.id,
            "reference": design_request.reference,
            "status": design_request.status,
            "created": result.created,
        }), 201 if result.created else 200
    except DesignServiceError as exc:
        db.session.rollback()
        logger.info("Design request rejected user_id=%s reason=%s", current_user.get("user_id"), type(exc).__name__)
        return jsonify({"message": str(exc)}), 400
    except Exception:
        db.session.rollback()
        logger.exception("Unexpected design request creation failure user_id=%s", current_user.get("user_id"))
        return jsonify({"message": "No se ha podido crear la solicitud de diseño."}), 500


@api.route('/design-requests/<int:design_request_id>/checkout-quote', methods=['POST'])
@jwt_required()
def design_request_checkout_quote(design_request_id):
    current_user = get_jwt_identity()
    design_request = db.session.get(DesignRequest, design_request_id)
    try:
        quote = build_design_checkout_quote(
            design_request=design_request,
            user_id=current_user["user_id"],
        )
        return jsonify(quote), 200
    except DesignServiceError as exc:
        logger.info("Design checkout quote rejected user_id=%s request_id=%s reason=%s", current_user.get("user_id"), design_request_id, type(exc).__name__)
        return jsonify({"message": str(exc)}), 400


@api.route('/design-requests/<int:design_request_id>/stripe/payment-intent', methods=['POST'])
@jwt_required(locations=["cookies"])
def create_design_stripe_payment_intent(design_request_id):
    import stripe

    stripe.api_key = os.getenv('STRIPE_SECRET_KEY')
    current_user = get_jwt_identity()
    data = request.get_json(silent=True) or {}
    allowed_fields = {"payment_method_id", "idempotency_key", "customer_data"}
    if not isinstance(data, dict) or set(data) - allowed_fields:
        return jsonify({"message": "La solicitud de pago contiene campos no permitidos."}), 400

    try:
        payment_method_id = data.get("payment_method_id")
        if not isinstance(payment_method_id, str) or not payment_method_id.strip():
            return jsonify({"message": "El método de pago es obligatorio."}), 400

        design_request = _get_owned_design_request_for_payment(current_user, design_request_id)
        customer_snapshot = _extract_design_customer_snapshot(data, current_user)
        checkout_session, _created = prepare_design_checkout_session(
            db_session=db.session,
            design_request=design_request,
            user_id=current_user["user_id"],
            payment_provider="stripe",
            idempotency_key=data.get("idempotency_key"),
            customer_snapshot=customer_snapshot,
        )
        checkout_quote = checkout_session.quote_snapshot
        validate_payment_amount("stripe", checkout_quote["total_amount"], currency="eur")
        amount = int(round(float(checkout_quote["total_amount"]) * 100))
        metadata = {
            "user_id": str(current_user["user_id"]),
            "design_request_id": str(design_request.id),
            "checkout_session_id": str(checkout_session.id),
            "checkout_kind": SERVICE_LINE_TYPE,
        }

        if checkout_session.payment_intent_id:
            intent = stripe.PaymentIntent.modify(
                checkout_session.payment_intent_id,
                amount=amount,
                payment_method=payment_method_id.strip(),
                metadata=metadata,
                receipt_email=customer_snapshot["email"],
            )
        else:
            intent = stripe.PaymentIntent.create(
                amount=amount,
                currency="eur",
                payment_method=payment_method_id.strip(),
                confirm=False,
                metadata=metadata,
                receipt_email=customer_snapshot["email"],
                idempotency_key=f"design-{checkout_session.public_checkout_token}",
            )

        checkout_session.payment_intent_id = intent["id"]
        checkout_session.provider_status = intent.get("status")
        checkout_session.status = _normalize_checkout_session_status(intent.get("status"), "stripe")
        db.session.commit()
        return jsonify({
            "clientSecret": intent["client_secret"],
            "paymentIntent": intent,
            "amount_source": "design_request_snapshot",
            "amount_used_cents": amount,
            "checkout_summary": checkout_quote,
            **_serialize_checkout_session_payment_state(checkout_session),
        }), 200
    except CustomerSnapshotValidationError as exc:
        db.session.rollback()
        return _customer_snapshot_validation_response(exc)
    except (DesignServiceError, PaymentAmountValidationError) as exc:
        db.session.rollback()
        logger.info("Design Stripe payment rejected user_id=%s request_id=%s reason=%s", current_user.get("user_id"), design_request_id, type(exc).__name__)
        return jsonify({"message": str(exc)}), 400
    except stripe.error.StripeError:
        db.session.rollback()
        logger.exception("Design Stripe provider error request_id=%s", design_request_id)
        return jsonify({"message": "No hemos podido preparar el pago. Inténtalo de nuevo."}), 502
    except Exception:
        db.session.rollback()
        logger.exception("Unexpected design Stripe payment failure request_id=%s", design_request_id)
        return jsonify({"message": "No hemos podido preparar el pago. Inténtalo de nuevo."}), 500


@api.route('/design-requests/<int:design_request_id>/paypal/create-order', methods=['POST'])
@jwt_required(locations=["cookies"])
def create_design_paypal_order(design_request_id):
    current_user = get_jwt_identity()
    data = request.get_json(silent=True) or {}
    allowed_fields = {"idempotency_key", "customer_data"}
    if not isinstance(data, dict) or set(data) - allowed_fields:
        return jsonify({"message": "La solicitud de pago contiene campos no permitidos."}), 400

    try:
        design_request = _get_owned_design_request_for_payment(current_user, design_request_id)
        customer_snapshot = _extract_design_customer_snapshot(data, current_user)
        checkout_session, _created = prepare_design_checkout_session(
            db_session=db.session,
            design_request=design_request,
            user_id=current_user["user_id"],
            payment_provider="paypal",
            idempotency_key=data.get("idempotency_key"),
            customer_snapshot=customer_snapshot,
        )
        validate_payment_amount("paypal", checkout_session.total_amount, currency="eur")
        existing_status = str(checkout_session.provider_status or "").upper()
        if checkout_session.provider_order_id and existing_status not in {
            "VOIDED", "CANCELED", "CANCELLED", "FAILED", "DECLINED", "DENIED"
        }:
            db.session.commit()
            return jsonify({
                **_serialize_checkout_session_payment_state(checkout_session),
                "provider": "paypal",
                "created_via": "existing_checkout_session",
            }), 200

        paypal_order = _paypal_request(
            "POST",
            "/v2/checkout/orders",
            payload=_build_paypal_order_request(checkout_session),
            request_id=f"paypal-design-{checkout_session.public_checkout_token}",
        )
        checkout_session.provider_order_id = paypal_order.get("id")
        checkout_session.provider_capture_id = None
        checkout_session.provider_status = paypal_order.get("status")
        checkout_session.status = _normalize_checkout_session_status(
            checkout_session.provider_status,
            payment_provider="paypal",
        )
        db.session.commit()
        return jsonify({
            **_serialize_checkout_session_payment_state(checkout_session),
            "approve_url": _get_paypal_approve_url(paypal_order),
            "provider": "paypal",
        }), 200
    except CustomerSnapshotValidationError as exc:
        db.session.rollback()
        return _customer_snapshot_validation_response(exc)
    except (DesignServiceError, PaymentAmountValidationError) as exc:
        db.session.rollback()
        return jsonify({"message": str(exc)}), 400
    except RuntimeError:
        db.session.rollback()
        logger.exception("Design PayPal provider error request_id=%s", design_request_id)
        return jsonify({"message": "No se ha podido iniciar el pago con PayPal."}), 502
    except Exception:
        db.session.rollback()
        logger.exception("Unexpected design PayPal payment failure request_id=%s", design_request_id)
        return jsonify({"message": "No se ha podido iniciar el pago con PayPal."}), 500


@api.route('/design-requests/<int:design_request_id>/confirmation', methods=['GET'])
@jwt_required()
def design_request_confirmation(design_request_id):
    current_user = get_jwt_identity()
    design_request = db.session.get(DesignRequest, design_request_id)
    if design_request is None or design_request.user_id != current_user["user_id"]:
        return jsonify({"message": "La solicitud de diseño no está disponible."}), 404

    checkout_session = (
        CheckoutSessions.query
        .filter_by(user_id=current_user["user_id"], design_request_id=design_request.id)
        .order_by(CheckoutSessions.id.desc())
        .first()
    )
    order = design_request.order
    return jsonify({
        "id": design_request.id,
        "reference": design_request.reference,
        "status": design_request.status,
        "lead_time_hours": design_request.lead_time_hours,
        "total_amount": f"{design_request.price_gross:.2f}",
        "currency": design_request.currency,
        "items": [{
            "product_name": item.product_name,
            "width_cm": f"{item.width_cm:g}",
            "height_cm": f"{item.height_cm:g}",
        } for item in design_request.items],
        "order": {"id": order.id, "locator": order.locator} if order else None,
        "checkout_status": checkout_session.status if checkout_session else None,
    }), 200


@api.route('/checkout/quote', methods=['POST'])
@jwt_required()
def checkout_quote():
    current_user = get_jwt_identity()
    data = request.get_json() or {}

    try:
        quote = _build_checkout_quote_from_request(current_user, data)

        response = jsonify(quote)
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200
    except ValueError as e:
        return jsonify({"message": str(e)}), 400
    except Exception as e:
        logger.exception("Unexpected error calculating checkout quote: %s", str(e))
        return jsonify({"message": "No hemos podido calcular el resumen del checkout."}), 500


@api.route('/cart/budget/pdf', methods=['POST'])
@jwt_required()
def download_cart_budget_pdf():
    """Download a non-fiscal budget from the authenticated user's live cart quote."""
    current_user = get_jwt_identity()
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"message": "La solicitud de presupuesto no es válida."}), 400

    discount_code = data.get("discount_code")
    if discount_code is not None and not isinstance(discount_code, str):
        return jsonify({"message": "El código de descuento no es válido."}), 400

    try:
        # Do not accept client-provided cart lines or amounts: quote the persisted cart again.
        quote = _build_checkout_quote_from_request(
            current_user,
            {"discount_code": discount_code},
        )
        if not quote.get("lines"):
            return jsonify({"message": "El carrito está vacío."}), 400

        pdf_bytes = render_cart_budget_pdf(quote=quote)
    except (ValueError, CartBudgetPdfError) as exc:
        return jsonify({"message": str(exc)}), 400
    except Exception:
        logger.exception("Unexpected error generating cart budget PDF")
        return jsonify({"message": "No se ha podido generar el presupuesto."}), 500

    filename = f"presupuesto-metalwolft-{datetime.now(timezone.utc).date().isoformat()}.pdf"
    response = send_file(
        BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename,
        max_age=0,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@api.route('/checkout/status', methods=['GET'])
@jwt_required()
def checkout_status():
    current_user = get_jwt_identity()
    checkout_token = request.args.get('checkout_token') or request.args.get('public_checkout_token')
    payment_intent_id = request.args.get('payment_intent_id')

    if not checkout_token and not payment_intent_id:
        return jsonify({
            "state": "not_found",
            "message": "Missing checkout identifier."
        }), 400

    if current_user.get("is_admin"):
        checkout_session = (
            _get_checkout_session_by_public_token(checkout_token)
            if checkout_token else
            _get_checkout_session_by_payment_intent(payment_intent_id)
        )
    else:
        checkout_session = (
            _get_checkout_session_by_public_token(
                checkout_token,
                user_id=current_user['user_id']
            )
            if checkout_token else
            _get_checkout_session_by_payment_intent(
                payment_intent_id,
                user_id=current_user['user_id']
            )
        )

    if not checkout_session:
        response = jsonify({
            "state": "not_found",
            "public_checkout_token": checkout_token,
            "payment_intent_id": payment_intent_id,
            "message": "Checkout not found."
        })
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200

    order = checkout_session.order
    if checkout_session.order_id and not order:
        order = Orders.query.get(checkout_session.order_id)

    session_status = checkout_session.status
    if order:
        state = "confirmed"
        message = "Pedido confirmado."
    elif session_status in ("payment_failed", "canceled"):
        state = "failed"
        message = "El pago no se completó correctamente."
    else:
        state = "processing"
        message = "Estamos confirmando tu pedido."

    purchase = None
    if state == "confirmed":
        try:
            purchase = build_confirmed_purchase_payload(
                order=order,
                checkout_session=checkout_session,
            )
        except CheckoutAnalyticsSnapshotError:
            logger.warning(
                "Checkout confirmado sin snapshot analitico valido: checkout_session=%s",
                checkout_session.id,
            )

    response = jsonify({
        "state": state,
        "message": message,
        "public_checkout_token": checkout_session.public_checkout_token,
        "payment_intent_id": checkout_session.payment_intent_id,
        "checkout_session_id": checkout_session.id,
        "checkout_session_status": session_status,
        "payment_provider": checkout_session.payment_provider,
        "provider_order_id": checkout_session.provider_order_id,
        "provider_capture_id": checkout_session.provider_capture_id,
        "provider_status": checkout_session.provider_status,
        "order_id": checkout_session.order_id,
        "order": order.serialize() if order else None,
        "email": (checkout_session.user.email if checkout_session.user else current_user.get("email")),
        "total_amount": checkout_session.total_amount,
        "shipping_cost": checkout_session.shipping_cost,
        "discount_code": checkout_session.discount_code,
        "discount_percent": checkout_session.discount_percent,
        "purchase": purchase,
    })
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Expose-Headers'] = 'Authorization'
    return response, 200


@api.route('/posts/<int:post_id>/comments', methods=['GET'])
def get_comments(post_id):
    try:
        comments = Comments.query.filter_by(post_id=post_id).all()
        if not comments:
            response = jsonify([])
        else:
            response = jsonify([comment.serialize() for comment in comments])
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200
    except Exception as e:
        logger.exception("Error al obtener los comentarios")
        return jsonify({"message": "Error al obtener los comentarios"}), 500


@api.route('/posts/<int:post_id>/comments', methods=['POST'])
@jwt_required()
def add_comment(post_id):
    try:
        current_user = get_jwt_identity()
        if not current_user:
            return jsonify({"message": "Autenticación requerida"}), 401

        user_id = current_user['user_id']  # Extraer el user_id del token

        data = request.get_json()
        if not data or not data.get("content"):
            return jsonify({"msg": "El contenido es requerido"}), 422

        new_comment = Comments(
            content=data["content"],
            post_id=post_id,
            user_id=user_id  
        )
        db.session.add(new_comment)
        db.session.commit()
        response = jsonify(new_comment.serialize())
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 201
    except Exception as e:
        db.session.rollback()
        logger.exception("Error al agregar el comentario")
        return jsonify({"message": "Error al agregar el comentario"}), 500


@api.route('/posts', methods=['GET'])
@jwt_required(optional=True)
def get_posts():
    try:
        posts = Posts.query.order_by(Posts.created_at.asc()).all()
        total_count = len(posts)

        response = jsonify([post.serialize() for post in posts])
        response.headers['X-Total-Count'] = total_count
        response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count, Authorization'
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 200
    except Exception as e:
        logger.exception("Error al obtener los posts")
        return jsonify({"message": "Error al obtener los posts"}), 500


@api.route('/posts/<int:post_id>', methods=['GET'])
@jwt_required(optional=True)
def get_post(post_id):
    try:
        post = Posts.query.get(post_id)
        if post:
            response = jsonify(post.serialize())
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 200
        return jsonify({"message": "Post no encontrado"}), 404
    except Exception as e:
        logger.exception("Error al obtener el post")
        return jsonify({"message": "Error al obtener el post"}), 500


@api.route('/posts', methods=['POST'])
@jwt_required()
def create_post():
    try:
        current_user = get_jwt_identity()
        if not current_user.get("is_admin"):
            return jsonify({"message": "Acceso prohibido: Solo administradores"}), 403

        data = request.json
        new_post = Posts(
            title=data.get('title'),
            content=data.get('content'),
            author_id=current_user.get('id'),
            image_url=data.get('image_url')
        )
        db.session.add(new_post)
        db.session.commit()
        response = jsonify(new_post.serialize())
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 201
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.exception("Error al crear el post")
        return jsonify({"message": "Error al crear el post"}), 500


@api.route('/posts/<int:post_id>', methods=['PUT'])
@jwt_required()
def update_post(post_id):
    try:
        current_user = get_jwt_identity()
        if not current_user.get("is_admin"):
            return jsonify({"message": "Acceso prohibido: Solo administradores"}), 403

        post = Posts.query.get(post_id)
        if not post:
            return jsonify({"message": "Post no encontrado"}), 404

        data = request.json
        post.title = data.get('title', post.title)
        post.content = data.get('content', post.content)
        post.image_url = data.get('image_url', post.image_url)
        post.updated_at = datetime.utcnow()

        db.session.commit()
        response = jsonify(post.serialize())
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.exception("Error al actualizar el post")
        return jsonify({"message": "Error al actualizar el post"}), 500


@api.route('/posts/<int:post_id>', methods=['DELETE'])
@jwt_required()
def delete_post(post_id):
    try:
        current_user = get_jwt_identity()
        if not current_user.get("is_admin"):
            return jsonify({"message": "Acceso prohibido: Solo administradores"}), 403

        post = Posts.query.get(post_id)
        if not post:
            return jsonify({"message": "Post no encontrado"}), 404

        db.session.delete(post)
        db.session.commit()
        response = jsonify({"message": "Post eliminado"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.exception("Error al eliminar el post")
        return jsonify({"message": "Error al eliminar el post"}), 500


@api.route("/login", methods=["OPTIONS", "POST"])
def login():
    if request.method == "OPTIONS":
        response = jsonify({"message": "Preflight request successful"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        response.headers.add("Access-Control-Allow-Headers", "Content-Type, Authorization")
        response.headers.add("Access-Control-Allow-Methods", "POST, OPTIONS")
        return response, 200

    data = request.json or {}

    raw_email = data.get("email")
    email = raw_email.strip().lower() if isinstance(raw_email, str) else None
    password = data.get("password")

    if not email or not password:
        response = jsonify({"message": "Correo o contraseña incorrectos"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        return response, 401

    user = db.session.execute(
        db.select(Users).where(Users.email == email)
    ).scalar()

    if not user or not user.password or user.is_active is False or not bcrypt.checkpw(
        password.encode("utf-8"),
        user.password.encode("utf-8")
    ):
        response = jsonify({"message": "Correo o contraseña incorrectos"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        return response, 401

    access_token = create_user_access_token(
        user,
        expires_delta=timedelta(hours=24)
    )

    payload = {"results": user.serialize(), "message": "Bienvenido"}
    if user.is_admin:
        payload["access_token"] = access_token
    response = jsonify(payload)
    maybe_set_login_cookie(response, user, access_token)
    return response, 200


def _customer_session_user():
    context = get_jwt_identity()
    user_id = context.get("user_id") if context else None
    user = db.session.get(Users, user_id) if isinstance(user_id, int) else None
    return user if user is not None and user.is_active is not False and not user.is_admin else None


def _customer_session_payload(user):
    return {
        "authenticated": True,
        "user": {"id": user.id, "firstname": user.firstname},
        "csrf_token": get_jwt().get("csrf"),
    }


@api.route("/auth/session", methods=["GET"])
@jwt_required(locations=["cookies"])
def customer_session():
    user = _customer_session_user()
    if user is None:
        return jsonify({"message": "Customer session unavailable."}), 401
    return jsonify(_customer_session_payload(user)), 200


@api.route("/auth/session/exchange", methods=["POST"])
@jwt_required(locations=["headers"])
def exchange_customer_session():
    from api.customer_cookie_auth import may_issue_customer_cookie
    if not may_issue_customer_cookie(current_app.config.get("APP_ENV", "production")):
        return jsonify({"message": "Origin not allowed."}), 403
    user = _customer_session_user()
    if user is None:
        return jsonify({"message": "Customer session unavailable."}), 401
    original_exp = get_jwt()["exp"]
    remaining = original_exp - int(datetime.now(timezone.utc).timestamp())
    if remaining <= 1:
        return jsonify({"message": "Access token expired."}), 401
    cookie_token = create_user_access_token(user, expires_delta=timedelta(seconds=remaining - 1))
    cookie_claims = decode_token(cookie_token)
    if cookie_claims["exp"] > original_exp:
        return jsonify({"message": "Access token expiry invalid."}), 401
    response = jsonify({"authenticated": True, "user": {"id": user.id, "firstname": user.firstname}, "csrf_token": cookie_claims["csrf"]})
    set_customer_access_cookie(response, cookie_token, cookie_claims["exp"])
    return response, 200


@api.route("/auth/session/logout", methods=["POST"])
@jwt_required(locations=["cookies"])
def logout_customer_session():
    response = jsonify({"authenticated": False})
    clear_customer_access_cookie(response)
    return response, 200


@api.route("/auth/google", methods=["POST"])
def google_login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"message": "Solicitud inválida."}), 400
    try:
        identity = verify_google_identity(data.get("credential"))
    except GoogleIdentityError as exc:
        return jsonify({"message": str(exc)}), 401

    linked = ExternalIdentity.query.filter_by(
        provider="google", provider_subject=identity["sub"]
    ).first()
    if linked:
        user = db.session.get(Users, linked.user_id)
        if user is None or user.is_active is False or user.is_admin:
            return jsonify({"message": "No se pudo acceder a esta cuenta."}), 403
    else:
        if Users.query.filter(func.lower(Users.email) == identity["email"]).first():
            return jsonify({
                "message": "Ya tienes una cuenta en MetalWolft. Accede con tu contraseña para vincular Google."
            }), 409
        user = Users(email=identity["email"], password=None, is_admin=False)
        try:
            db.session.add(user)
            db.session.flush()
            db.session.add(ExternalIdentity(
                user_id=user.id, provider="google", provider_subject=identity["sub"]
            ))
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return jsonify({"message": "No se pudo crear la cuenta. Inténtalo de nuevo."}), 409

        try:
            rendered_welcome_email = render_account_welcome_email(
                customer_firstname=user.firstname,
                login_url="https://www.metalwolft.com/login",
            )
            if not send_email(
                subject="¡Bienvenido a Metal Wolft!",
                recipients=[user.email],
                body=rendered_welcome_email.text,
                html=rendered_welcome_email.html,
            ):
                current_app.logger.warning("No se pudo enviar el email de bienvenida de Google.")
        except Exception:
            current_app.logger.warning("No se pudo enviar el email de bienvenida de Google.")

    access_token = create_user_access_token(user, expires_delta=timedelta(hours=24))
    response = jsonify({
        "results": user.serialize(),
    })
    maybe_set_login_cookie(response, user, access_token)
    return response, 200


@api.route("/auth/google/link", methods=["GET", "POST"])
@jwt_required()
def link_google_identity():
    context = get_jwt_identity()
    user_id = context.get("user_id") if context else None
    user = db.session.get(Users, user_id) if isinstance(user_id, int) else None
    if user is None or user.is_active is False or user.is_admin:
        return jsonify({"message": "Sesión no válida."}), 401

    if request.method == "GET":
        linked = ExternalIdentity.query.filter_by(user_id=user.id, provider="google").first()
        return jsonify({"linked": linked is not None}), 200

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"message": "Solicitud inválida."}), 400
    password = data.get("password")
    if not isinstance(password, str) or len(password) > 1024 or not user.password or not bcrypt.checkpw(
        password.encode("utf-8"), user.password.encode("utf-8")
    ):
        return jsonify({"message": "Confirma tu contraseña para vincular Google."}), 403
    try:
        identity = verify_google_identity(data.get("credential"))
    except GoogleIdentityError as exc:
        return jsonify({"message": str(exc)}), 401

    linked = ExternalIdentity.query.filter_by(provider="google", provider_subject=identity["sub"]).first()
    if linked:
        if linked.user_id == user.id:
            return jsonify({"message": "Google ya está vinculado a tu cuenta."}), 200
        return jsonify({"message": "Esta cuenta Google ya está vinculada."}), 409
    if ExternalIdentity.query.filter_by(user_id=user.id, provider="google").first():
        return jsonify({"message": "Tu cuenta ya tiene un acceso Google vinculado."}), 409

    db.session.add(ExternalIdentity(
        user_id=user.id, provider="google", provider_subject=identity["sub"]
    ))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"message": "No se pudo vincular Google. Inténtalo de nuevo."}), 409
    return jsonify({"message": "Google vinculado a tu cuenta."}), 200


@api.route("/protected", methods=["GET"])
@jwt_required()
def protected():
    response_body = {}
    current_user = get_jwt_identity()
    if current_user and current_user.get("is_admin") is True:
        response_body['message'] = f'Access granted {current_user["email"]}'
        response_body['results'] = current_user
        return jsonify(response_body), 200

    response_body['message'] = 'Acceso denegado: se requieren permisos de administrador'
    response_body['results'] = {}
    return jsonify(response_body), 403


@api.route("/signup", methods=["OPTIONS", "POST"])
def signup():
    if request.method == "OPTIONS":
        response = jsonify({"message": "Preflight request successful"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        response.headers.add("Access-Control-Allow-Headers", "Content-Type, Authorization")
        response.headers.add("Access-Control-Allow-Methods", "POST, OPTIONS")
        return response, 200

    data = request.json or {}

    # 🔒 Normalizar email
    raw_email = data.get("email")
    email = raw_email.strip().lower() if isinstance(raw_email, str) else None
    password = data.get("password")

    if not email or "@" not in email:
        response = jsonify({"message": "Email inválido"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        return response, 400

    if not password:
        response = jsonify({"message": "Contraseña requerida"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        return response, 400

    # 🔎 Comprobar duplicados
    existing_user = db.session.execute(
        db.select(Users).where(Users.email == email)
    ).scalar()

    if existing_user:
        response = jsonify({"message": "Ya existe un usuario registrado con este correo"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        return response, 409

    # 🔐 Hash password
    hashed_password = bcrypt.hashpw(
        password.encode("utf-8"),
        bcrypt.gensalt()
    )

    # 👤 Crear usuario normal (NO admin)
    user = Users(
        email=email,
        password=hashed_password.decode("utf-8"),
        is_admin=False
    )

    db.session.add(user)
    db.session.commit()

    # --- Emails ---
    # 1) Bienvenida al usuario
    rendered_welcome_email = render_account_welcome_email(
        customer_firstname=user.firstname,
        login_url="https://www.metalwolft.com/login",
    )
    try:
        send_email(
            subject="¡Bienvenido a Metal Wolft!",
            recipients=[email],
            body=rendered_welcome_email.text,
            html=rendered_welcome_email.html
        )
    except Exception as e:
        current_app.logger.warning(
            f"No se pudo enviar el email de bienvenida a {email}: {e}"
        )

    try:
        admin_recipients = get_admin_recipients()
        if admin_recipients:
            ip = request.headers.get("X-Forwarded-For", request.remote_addr)
            html_body_admin = f"""
            <h3>Nuevo registro</h3>
            <ul>
              <li>Email: <b>{email}</b></li>
              <li>IP: {ip}</li>
              <li>User ID: {user.id}</li>
            </ul>
            """
            send_email(
                subject="Nuevo registro en la web",
                recipients=admin_recipients,
                body=f"Nuevo registro: {email}",
                html=html_body_admin
            )
    except Exception as e:
        current_app.logger.warning(
            f"No se pudo notificar a admins del registro de {email}: {e}"
        )

    access_token = create_user_access_token(user)
    response = jsonify({
        "results": user.serialize(),
        "message": "Usuario registrado"
    })
    response.headers.add("Access-Control-Allow-Origin", "*")
    maybe_set_login_cookie(response, user, access_token)
    return response, 201


@api.route('/users', methods=['GET'])
@jwt_required()
def get_users():
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    # Parámetros para paginación y orden desde React-Admin
    start = request.args.get('_start', type=int, default=0)
    end   = request.args.get('_end', type=int, default=10)
    sort  = request.args.get('_sort', default='id')
    order = request.args.get('_order', default='DESC').upper()

    # 🔥 Fuerza DESC cuando el sort es por ID
    if sort == 'id':
        order = 'DESC'

    sort_col = getattr(Users, sort, Users.id)
    query = Users.query.order_by(
        sort_col.desc() if order == 'DESC' else sort_col.asc()
    )

    total_count = query.count()

    if start is not None and end is not None and end > start:
        query = query.offset(start).limit(end - start)

    users = query.all()

    response = jsonify([_serialize_user_for_admin(user) for user in users])
    response.headers['X-Total-Count'] = str(total_count)
    response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
    response.headers['Access-Control-Allow-Origin'] = '*'
    return response, 200


@api.route('/users', methods=['POST'])
@jwt_required()
def create_user():
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    data = request.json or {}
    raw_email = data.get('email')
    email = raw_email.strip().lower() if isinstance(raw_email, str) else None
    password = data.get('password')

    if not email or "@" not in email:
        return jsonify({"message": "Email inválido"}), 400

    if not password:
        return jsonify({"message": "Contraseña requerida"}), 400

    hashed_password = bcrypt.hashpw(
        password.encode("utf-8"),
        bcrypt.gensalt()
    )

    new_user = Users(
        email=email,
        password=hashed_password.decode("utf-8"),
        firstname=data.get('firstname'),
        lastname=data.get('lastname'),
        is_admin=data.get('is_admin', False)
    )
    db.session.add(new_user)
    db.session.commit()
    return jsonify(new_user.serialize()), 201


@api.route('/users/<int:user_id>', methods=['GET'])
@jwt_required()
def get_user(user_id):
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    user = Users.query.get(user_id)
    if not user:
        return jsonify({"message": "User not found"}), 404

    response = jsonify(_serialize_user_for_admin(user))
    response.headers['Access-Control-Allow-Origin'] = '*'
    return response, 200


@api.route('/users/<int:user_id>', methods=['PUT'])
@jwt_required()
def update_user(user_id):
    current_user = get_jwt_identity()

    # 🔒 Permisos: solo el propio usuario o admin
    if current_user.get("user_id") != user_id and not current_user.get("is_admin"):
        response = jsonify({
            "message": "Access forbidden: Only admins or the user themselves can update the profile"
        })
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 403

    user = Users.query.get(user_id)
    if not user:
        response = jsonify({"message": "User not found"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 404

    data = request.json or {}

    # 🧾 Campos que el USUARIO puede editar
    editable_fields_user = [
        "firstname",
        "lastname",
        "shipping_address",
        "shipping_city",
        "shipping_postal_code",
        "billing_address",
        "billing_city",
        "billing_postal_code",
        "CIF",
    ]

    # 🛠️ Admin: puede editar email (normalizado) y flags
    if current_user.get("is_admin"):
        raw_email = data.get("email")
        if isinstance(raw_email, str):
            email = raw_email.strip().lower()
            if email and "@" in email:
                user.email = email

        if "is_admin" in data:
            user.is_admin = bool(data.get("is_admin"))

        if "is_active" in data:
            user.is_active = bool(data.get("is_active"))

    # 👤 Usuario (y admin): solo campos de perfil
    for field in editable_fields_user:
        if field in data:
            setattr(user, field, data[field])

    try:
        db.session.commit()
        response = jsonify({
            "message": "User updated",
            "results": user.serialize()
        })
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type,Authorization'
        response.headers['Access-Control-Allow-Methods'] = 'PUT, OPTIONS'
        return response, 200

    except Exception as e:
        db.session.rollback()
        response = jsonify({
            "message": "An error occurred while updating user",
            "error": str(e)
        })
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 500


@api.route('/users/<int:user_id>', methods=['DELETE'])
@jwt_required()
def delete_user(user_id):
    from api.user_deletion_service import UserDeletionBlocked, delete_user_without_history
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        response = jsonify({"message": "Access forbidden: Admins only"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 403
    user = Users.query.get(user_id)
    if not user:
        response = jsonify({"message": "User not found!"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 404
    try:
        delete_user_without_history(user)
    except UserDeletionBlocked as exc:
        return jsonify({"message": str(exc)}), 409
    except Exception:
        current_app.logger.exception("User deletion failed")
        return jsonify({"message": "No se pudo eliminar la cuenta."}), 500
    response = jsonify({"message": "User deleted!"})
    response.headers['Access-Control-Allow-Origin'] = '*'
    return response, 200


@api.route('/categories', methods=['GET'])
def get_all_categories():
    try:
        categories = Categories.query.all()
        response_data = []
        for category in categories:
            product_count = publicly_discoverable_products_query().filter(
                Products.categoria_id == category.id
            ).count()
            subcategories = Subcategories.query.filter_by(categoria_id=category.id).all()
            subcategories_data = []
            for subcat in subcategories:
                subcat_product_count = publicly_discoverable_products_query().filter(
                    Products.subcategoria_id == subcat.id
                ).count()
                subcategories_data.append({
                    **subcat.serialize(),
                    "product_count": subcat_product_count
                })
            response_data.append({
                **category.serialize(),
                "product_count": product_count,
                "subcategories": subcategories_data
            })
        response = jsonify(response_data)
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 200
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.exception("Error retrieving categories")
        response = jsonify({"message": "Error retrieving categories"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 500


@api.route('/categories', methods=['POST'])
@jwt_required()
def create_category():
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        response = jsonify({"message": "Acceso prohibido: Solo administradores"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 403

    data = request.get_json()
    nombre = data.get('nombre')
    descripcion = data.get('descripcion')
    parent_id = data.get('parent_id')

    if not nombre:
        response = jsonify({"message": "El nombre de la categoría es obligatorio"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 400

    new_category = Categories(nombre=nombre, descripcion=descripcion, parent_id=parent_id)
    db.session.add(new_category)
    db.session.commit()

    response = jsonify(new_category.serialize())
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Expose-Headers'] = 'Authorization'
    return response, 201


@api.route('/categories/<int:category_id>', methods=['PUT'])
@jwt_required()
def update_category(category_id):
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        response = jsonify({"message": "Acceso prohibido: Solo administradores"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 403

    category = Categories.query.get(category_id)
    if not category:
        response = jsonify({"message": "Categoría no encontrada"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 404

    data = request.get_json()
    category.nombre = data.get('nombre', category.nombre)
    category.descripcion = data.get('descripcion', category.descripcion)
    category.parent_id = data.get('parent_id', category.parent_id)

    db.session.commit()

    response = jsonify(category.serialize())
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Expose-Headers'] = 'Authorization'
    return response, 200


@api.route('/categories/<int:category_id>/subcategories', methods=['GET'])
def get_subcategories(category_id):
    try:
        subcategories = Categories.query.filter_by(parent_id=category_id).all()
        print("Subcategories fetched from database:", subcategories)
        response = jsonify([subcategory.serialize() for subcategory in subcategories])
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.exception("Error retrieving subcategories")
        response = jsonify({"message": "Error retrieving subcategories"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 500


@api.route("/category/<string:slug>/products", methods=["GET"])
def get_products_by_category(slug):
    category = Categories.query.filter_by(slug=slug).first()
    if not category:
        return jsonify({"message": "Categoría no encontrada"}), 404

    products = (
        publicly_discoverable_products_query()
        .filter_by(categoria_id=category.id)
        .options(selectinload(Products.images))
        .order_by(Products.sort_order.asc(), Products.id.asc())    
        .all()
    )
    return jsonify([
        {**product.serialize(), "images": [image.serialize() for image in product.ordered_additional_images()]}
        for product in products
    ]), 200


@api.route("/sitemap/products", methods=["GET"])
def get_sitemap_products():
    products = (
        publicly_accessible_products_query()
        .join(Categories, Products.categoria_id == Categories.id)
        .filter(Products.slug != "reja-fija-poole")
        .with_entities(
            Categories.slug.label("category_slug"),
            Products.slug.label("product_slug"),
        )
        .order_by(Categories.slug.asc(), Products.slug.asc())
        .all()
    )

    return jsonify(
        [
            {
                "category_slug": product.category_slug,
                "slug": product.product_slug,
            }
            for product in products
        ]
    ), 200


@api.route('/products', methods=['GET'])
def get_products():
    category_id = request.args.get('category_id', type=int)
    subcategory_id = request.args.get('subcategory_id', type=int)
    try:
        query = publicly_discoverable_products_query()
        if subcategory_id:
            query = query.filter(Products.subcategoria_id == subcategory_id)
        elif category_id:
            subcategory_ids = [sub.id for sub in Subcategories.query.filter_by(categoria_id=category_id).all()]
            ids_to_filter = [category_id] + subcategory_ids
            query = query.filter(
                (Products.categoria_id == category_id) |
                (Products.subcategoria_id.in_(subcategory_ids))
            )

        total_count = query.count()
        
        products = query.order_by(
            Products.sort_order.asc(),
            Products.id.asc()
        ).all()
        response = jsonify([product.serialize_with_images() for product in products])
        
        response.headers['X-Total-Count'] = total_count
        response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count, Authorization'
        response.headers['Access-Control-Allow-Origin'] = '*'
        
        return response, 200
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.exception("Error retrieving products")
        response = jsonify({"message": "Error retrieving products"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 500


@api.route('/products', methods=['POST'])
@jwt_required()
def create_product():
    current_user = get_jwt_identity()
    if not current_user or not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    data = request.form  
    nombre = data.get('nombre')
    descripcion = data.get('descripcion')
    precio = data.get('precio')
    imagen = data.get('imagen')
    categoria_id = data.get('categoria_id')
    subcategoria_id = data.get('subcategoria_id')
    subcategoria = Subcategories.query.get(subcategoria_id)
    if not subcategoria:
        return jsonify({"message": "La subcategoría especificada no existe"}), 400
    categoria_id = subcategoria.categoria_id
    new_product = Products(
        nombre=nombre,
        descripcion=descripcion,
        precio=precio,
        imagen=imagen,
        categoria_id=categoria_id,
        subcategoria_id=subcategoria_id
    )
    try:
        db.session.add(new_product)
        db.session.commit()
        return jsonify(new_product.serialize_with_images()), 201
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.exception("Error al crear el producto")
        return jsonify({"message": "Error al crear el producto"}), 500


@api.route('/<string:category_slug>/<string:product_slug>', methods=['GET'])
def get_product_by_category_and_slug(category_slug, product_slug):
    try:
        category, product = resolve_publicly_accessible_product_by_slugs(
            category_slug,
            product_slug,
        )
        if not category:
            return jsonify({"message": "Category not found"}), 404

        if not product:
            return jsonify({"message": "Product not found in this category"}), 404
        response = jsonify(product.serialize_with_images())
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200
    except Exception as e:
        logger.exception("Error al obtener el producto por categoría y slug")
        return jsonify({"message": "Error fetching product"}), 500


@api.route('/products/<int:product_id>', methods=['GET'])
def get_product(product_id):
    product = publicly_accessible_products_query().filter(
        Products.id == product_id
    ).first()
    if not product:
        return jsonify({"message": "Product not found"}), 404
    response = jsonify(product.serialize_with_images())
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Expose-Headers'] = 'Authorization'
    return response, 200


@api.route('/products/<int:product_id>/quote', methods=['POST'])
def get_product_quote(product_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"message": "La configuración no es válida"}), 400

    allowed_fields = {"alto", "ancho", "anclaje", "color", "screw_option", "quantity"}
    if set(data) - allowed_fields:
        return jsonify({"message": "La configuración contiene campos no permitidos"}), 400

    try:
        product = publicly_accessible_products_query().filter(
            Products.id == product_id
        ).first()
        if not product:
            return jsonify({"message": "Product not found"}), 404

        quote = build_product_configuration_quote(
            product=product,
            alto=data.get("alto"),
            ancho=data.get("ancho"),
            anclaje=data.get("anclaje"),
            color=data.get("color"),
            screw_option=data.get("screw_option"),
            quantity=data.get("quantity", 1),
        )
        return jsonify(quote), 200
    except ValueError as error:
        return jsonify({"message": str(error)}), 400
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Error building product quote for product %s", product_id)
        return jsonify({"message": "Quote service unavailable"}), 503
    except Exception:
        logger.exception("Unexpected error building product quote for product %s", product_id)
        return jsonify({"message": "Internal server error"}), 500


@api.route('/products/<int:product_id>/configuration', methods=['GET'])
def get_product_configuration(product_id):
    try:
        product = publicly_accessible_products_query().filter(
            Products.id == product_id
        ).first()
        if not product:
            return jsonify({"message": "Product not found"}), 404

        ensure_product_available_for_sale(product)
        return jsonify(serialize_configurator_configuration(product.id)), 200
    except ValueError as error:
        return jsonify({"message": str(error)}), 400
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Error loading product configuration for product %s", product_id)
        return jsonify({"message": "Configuration service unavailable"}), 503
    except Exception:
        logger.exception("Unexpected error loading product configuration for product %s", product_id)
        return jsonify({"message": "Internal server error"}), 500


@api.route('/products/<int:product_id>', methods=['PUT', 'DELETE'])
@jwt_required()
def handle_product(product_id):
    product = Products.query.get(product_id)
    if not product:
        return jsonify({"message": "Product not found"}), 404

    current_user = get_jwt_identity()
    if request.method == 'PUT':
        if not current_user or not current_user.get("is_admin"):
            return jsonify({"message": "Access forbidden: Admins only"}), 403
        data = request.json
        try:
            product.nombre = data.get('nombre', product.nombre)
            product.descripcion = data.get('descripcion', product.descripcion)
            product.precio = data.get('precio', product.precio)
            product.categoria_id = data.get('categoria_id', product.categoria_id)
            previous_primary = product.imagen
            product.imagen = data.get('imagen', product.imagen)
            if 'images' in data:
                from api.product_image_order_service import replace_additional_images
                replace_additional_images(db.session, product, data['images'], previous_primary)
            db.session.commit()
            response = jsonify(product.serialize_with_images())
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 200
        except ValueError as e:
            db.session.rollback()
            return jsonify({"message": str(e)}), 400
        except SQLAlchemyError as e:
            db.session.rollback()
            logger.exception("An error occurred while updating the product.")
            return jsonify({"message": "An error occurred while updating the product."}), 500
    elif request.method == 'DELETE':
        if not current_user or not current_user.get("is_admin"):
            return jsonify({"message": "Access forbidden: Admins only"}), 403
        try:
            db.session.delete(product)
            db.session.commit()
            response = jsonify({"message": "Product deleted successfully."})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 200
        except SQLAlchemyError as e:
            db.session.rollback()
            logger.exception("An error occurred while deleting the product.")
            return jsonify({"message": "An error occurred while deleting the product."}), 500


@api.route('/products/<int:product_id>/images', methods=['POST'])
@jwt_required()
def add_product_images(product_id):
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403
    product = Products.query.get(product_id)
    if not product:
        return jsonify({"message": "Product not found"}), 404
    data = request.get_json()
    image_urls = data.get('images', [])
    if not isinstance(image_urls, list) or not all(isinstance(url, str) for url in image_urls):
        return jsonify({"message": "Invalid images format. Expected a list of URLs."}), 400
    try:
        for image_url in image_urls:
            new_image = ProductImages(product_id=product_id, image_url=image_url)
            db.session.add(new_image)
        db.session.commit()
        response = jsonify({"message": "Images added successfully.", "product": product.serialize_with_images()})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 201
    except SQLAlchemyError as e:
        db.session.rollback()
        logger.exception("An error occurred while adding images.")
        return jsonify({"message": "An error occurred while adding images."}), 500


@api.route('/product_images', methods=['GET'])
@jwt_required()
def get_product_images():
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403
    product_images = ProductImages.query.all()
    total_count = len(product_images)
    response = jsonify([image.serialize() for image in product_images])
    response.headers['X-Total-Count'] = total_count
    response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count, Authorization'
    response.headers['Access-Control-Allow-Origin'] = '*'
    return response, 200


@api.route('/customer/orders', methods=['GET'])
@jwt_required()
def get_customer_orders():
    customer_id = _get_authenticated_customer_id()
    if customer_id is None:
        return jsonify({"message": "Invalid customer session"}), 401

    orders = (
        Orders.query
        .options(joinedload(Orders.design_request))
        .filter(Orders.user_id == customer_id)
        .order_by(Orders.order_date.desc(), Orders.id.desc())
        .all()
    )

    return jsonify({
        "orders": [serialize_customer_order_summary(order) for order in orders]
    }), 200


@api.route('/customer/orders/<int:order_id>', methods=['GET'])
@jwt_required()
def get_customer_order_detail(order_id):
    customer_id = _get_authenticated_customer_id()
    if customer_id is None:
        return jsonify({"message": "Invalid customer session"}), 401

    order = (
        Orders.query
        .options(
            joinedload(Orders.order_details).joinedload(OrderDetails.product),
            joinedload(Orders.design_request).selectinload(DesignRequest.items).selectinload(DesignRequestItem.deliverables),
            joinedload(Orders.design_request).selectinload(DesignRequest.items).joinedload(DesignRequestItem.product).joinedload(Products.categoria),
        )
        .filter(Orders.id == order_id, Orders.user_id == customer_id)
        .first()
    )

    if not order:
        return jsonify({"message": "Order not found"}), 404

    invoice = _get_customer_order_invoice(order.id)
    invoice_pdf_available = _customer_order_invoice_pdf_available(invoice)

    return jsonify({
        "order": serialize_customer_order_detail(
            order,
            invoice,
            invoice_pdf_available=invoice_pdf_available,
        )
    }), 200


@api.route('/customer/orders/<int:order_id>/invoice', methods=['GET'])
@jwt_required()
def download_customer_order_invoice(order_id):
    customer_id = _get_authenticated_customer_id()
    if customer_id is None:
        return jsonify({"message": "Invalid customer session"}), 401

    try:
        order = (
            Orders.query
            .filter(Orders.id == order_id, Orders.user_id == customer_id)
            .first()
        )
        if not order:
            return jsonify({"message": "Invoice not found"}), 404

        invoice = _get_customer_order_invoice(order.id)
        if not invoice:
            return jsonify({"message": "Invoice not found"}), 404

        try:
            resolved_pdf = resolve_invoice_pdf_download(
                invoice,
                current_app.config.get('INVOICE_FOLDER'),
            )
        except (
            InvoicePdfDownloadUnavailable,
            InvoicePdfDownloadFileMissing,
            InvoicePdfDownloadInvalidPath,
        ):
            return jsonify({"message": "Invoice not found"}), 404

        return send_file(
            resolved_pdf.file_path,
            as_attachment=True,
            download_name=resolved_pdf.download_name,
            mimetype='application/pdf',
        )
    except Exception:
        current_app.logger.exception(
            "Unexpected customer invoice download error for order_id=%s",
            order_id,
        )
        return jsonify({"message": "No se ha podido descargar la factura."}), 500


@api.route('/customer/orders/<int:order_id>/design-files/<int:file_id>', methods=['GET'])
@jwt_required()
def download_customer_design_file(order_id, file_id):
    customer_id = _get_authenticated_customer_id()
    if customer_id is None:
        return jsonify({"message": "Invalid customer session"}), 401
    file = (
        db.session.query(DesignDeliverable)
        .join(DesignRequestItem, DesignDeliverable.design_request_item_id == DesignRequestItem.id)
        .join(DesignRequest, DesignRequestItem.design_request_id == DesignRequest.id)
        .join(Orders, DesignRequest.order_id == Orders.id)
        .filter(
            DesignDeliverable.id == file_id,
            DesignDeliverable.active.is_(True),
            DesignRequest.status == DesignRequest.STATUS_DELIVERED,
            Orders.id == order_id,
            Orders.user_id == customer_id,
            DesignRequest.user_id == customer_id,
        )
        .one_or_none()
    )
    if file is None:
        return jsonify({"message": "Design file not found"}), 404
    try:
        content = get_private_object_storage(current_app).get_object(storage_key=file.storage_key)
    except (PrivateObjectStorageConfigurationError, PrivateObjectStorageOperationError):
        current_app.logger.warning("Private design file unavailable file_id=%s", file_id)
        return jsonify({"message": "Design file not found"}), 404
    response = send_file(
        BytesIO(content), mimetype=file.mime_type, as_attachment=True,
        download_name=file.filename, max_age=0,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@api.route('/customer/orders/<int:order_id>/design-result', methods=['GET'])
@jwt_required()
def download_customer_order_design_result(order_id):
    customer_id = _get_authenticated_customer_id()
    if customer_id is None:
        return jsonify({"message": "Invalid customer session"}), 401

    try:
        order = (
            Orders.query
            .options(
                joinedload(Orders.order_details),
                joinedload(Orders.design_request),
            )
            .filter(Orders.id == order_id, Orders.user_id == customer_id)
            .first()
        )
        if not order or not is_design_service_only_order(order):
            return jsonify({"message": "Design result not found"}), 404

        design_request = order.design_request
        if (
            design_request is None
            or design_request.user_id != customer_id
            or not is_design_result_available(design_request)
        ):
            return jsonify({"message": "Design result not found"}), 404

        try:
            storage = get_private_object_storage(current_app)
            from api.design_delivery_service import active_deliverables
            deliverables = active_deliverables(design_request)
            if deliverables or design_request.customer_message:
                archive = BytesIO()
                with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
                    if design_request.customer_message:
                        bundle.writestr("mensaje.txt", design_request.customer_message.encode("utf-8"))
                    for item in design_request.items:
                        for file in item.deliverables:
                            if file.active:
                                safe_name = secure_filename(file.filename) or f"archivo-{file.id}"
                                bundle.writestr(
                                    f"diseno-{item.id}/{file.id}-{safe_name}",
                                    storage.get_object(storage_key=file.storage_key),
                                )
                    if design_request.result_storage_key:
                        bundle.writestr(
                            f"resultado-anterior/{secure_filename(design_result_download_filename(design_request))}",
                            storage.get_object(storage_key=design_request.result_storage_key),
                        )
                content = archive.getvalue()
                mime_type = "application/zip"
                filename = f"diseno-previo-{design_request.reference}.zip"
            else:
                content = storage.get_object(storage_key=design_request.result_storage_key)
                mime_type = design_request.result_mime
                filename = design_result_download_filename(design_request)
        except (
            PrivateObjectStorageConfigurationError,
            PrivateObjectStorageOperationError,
        ):
            current_app.logger.warning(
                "Private design-result download unavailable order_id=%s",
                order_id,
            )
            return jsonify({"message": "Design result not found"}), 404

        response = send_file(
            BytesIO(content),
            mimetype=mime_type,
            as_attachment=True,
            download_name=filename,
            max_age=0,
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    except Exception:
        current_app.logger.exception(
            "Unexpected customer design-result download error for order_id=%s",
            order_id,
        )
        return jsonify({"message": "No se ha podido descargar el diseño."}), 500


def _get_customer_order_invoice(order_id):
    return (
        Invoices.query
        .filter(
            Invoices.order_id == order_id,
            Invoices.invoice_number.isnot(None),
            Invoices.invoice_number != "",
            or_(Invoices.invoice_type == "ordinary", Invoices.invoice_type.is_(None)),
        )
        .order_by(
            case((Invoices.invoice_type == "ordinary", 0), else_=1),
            Invoices.id.desc(),
        )
        .first()
    )


def _customer_order_invoice_pdf_available(invoice):
    if not invoice:
        return False

    try:
        resolve_invoice_pdf_download(
            invoice,
            current_app.config.get('INVOICE_FOLDER'),
        )
        return True
    except (
        InvoicePdfDownloadUnavailable,
        InvoicePdfDownloadFileMissing,
        InvoicePdfDownloadInvalidPath,
    ):
        return False


def _get_authenticated_customer_id():
    current_user = get_jwt_identity()
    customer_id = current_user.get("user_id") if current_user else None

    if not isinstance(customer_id, int):
        return None

    if db.session.get(Users, customer_id) is None:
        return None

    return customer_id


@api.route('/orders', methods=['GET', 'POST'])
@jwt_required()
def handle_orders():
    current_user = get_jwt_identity()

    if request.method == 'GET':
        try:
            # 🔥 Soporte de paginación y orden
            start = request.args.get('_start', type=int, default=0)
            end = request.args.get('_end', type=int, default=10)
            sort = request.args.get('_sort', default='id')
            order = request.args.get('_order', default='DESC').upper()

            # 🔥 Si el sort es por ID, forzamos DESC
            if sort == 'id':
                order = 'DESC'

            sort_col = getattr(Orders, sort, Orders.id)

            # 🔑 Admin ve todo, usuarios solo lo suyo
            if current_user.get("is_admin"):
                query = Orders.query
            else:
                query = Orders.query.filter_by(user_id=current_user['user_id'])

            query = query.order_by(
                sort_col.desc() if order == 'DESC' else sort_col.asc()
            )

            total_count = query.count()

            # 🔥 Paginación real
            if start is not None and end is not None and end > start:
                query = query.offset(start).limit(end - start)

            orders = query.all()
            results = [order.serialize() for order in orders]

            # Respuesta con headers para React-Admin
            response = jsonify(results)
            response.headers['X-Total-Count'] = str(total_count)
            response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
            response.headers['Access-Control-Allow-Origin'] = '*'
            return response, 200
        except Exception as e:
            logger.error(f"Error al obtener las órdenes: {str(e)}")
            return jsonify({"message": "Error fetching orders", "error": str(e)}), 500

    if request.method == 'POST':
        data = request.get_json() or {}
        logger.info("Solicitud de cierre de pedido recibida para user_id=%s", current_user['user_id'])
        try:
            payment_intent_id = data.get("payment_intent_id")
            if not payment_intent_id:
                logger.warning(
                    "Intento bloqueado de crear order sin payment_intent_id para user_id=%s",
                    current_user['user_id']
                )
                return jsonify({
                    "message": "payment_intent_id is required to finalize an order."
                }), 400

            customer_snapshot = {}
            checkout_session = None

            checkout_session = _get_checkout_session_by_payment_intent(
                payment_intent_id,
                user_id=current_user['user_id'],
                for_update=True
            )

            if not checkout_session:
                return jsonify({"message": "Checkout session not found for this payment intent."}), 409

            if checkout_session.order_id:
                existing_order = Orders.query.filter_by(
                    id=checkout_session.order_id,
                    user_id=current_user['user_id']
                ).first()
                if existing_order:
                    db.session.commit()
                    response = jsonify({
                        "data": existing_order.serialize(),
                        "message": "Order already created for this payment intent."
                    })
                    response.headers['Access-Control-Allow-Origin'] = '*'
                    response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
                    return response, 200

                logger.warning(
                    "Checkout session %s apunta a una order inexistente (%s) desde /orders. Se reintentará el cierre.",
                    checkout_session.id,
                    checkout_session.order_id
                )
                checkout_session.order_id = None

            customer_snapshot = _extract_customer_snapshot(data)

            import stripe
            stripe.api_key = os.getenv('STRIPE_SECRET_KEY')
            intent = stripe.PaymentIntent.retrieve(payment_intent_id)
            checkout_session.status = _normalize_checkout_session_status(intent.get("status"))

            if customer_snapshot:
                checkout_session.customer_snapshot = _merge_customer_snapshot(
                    checkout_session.customer_snapshot,
                    customer_snapshot,
                )
                customer_snapshot = checkout_session.customer_snapshot

            if checkout_session.status != "paid":
                db.session.commit()
                return jsonify({"message": "PaymentIntent is not completed yet."}), 409

            if not checkout_session.quote_snapshot or not checkout_session.quote_snapshot.get("lines"):
                db.session.rollback()
                return jsonify({"message": "Checkout snapshot not available for this payment intent."}), 409

            if not stripe_payment_matches_quote(intent, checkout_session.quote_snapshot):
                checkout_session.status = "processing"
                db.session.commit()
                logger.error(
                    "Stripe payment mismatch: checkout_session=%s payment_intent_id=%s; manual review required",
                    checkout_session.id, payment_intent_id
                )
                return jsonify({"message": "Payment requires manual review."}), 409

            logger.info(
                "Cierre de pedido en /orders actuando como fallback controlado para payment_intent %s",
                payment_intent_id
            )
            checkout_quote = checkout_session.quote_snapshot

            comparison = _build_checkout_comparison_from_request(checkout_quote, data)

            if comparison.get("has_difference"):
                logger.warning(
                    "Checkout mismatch detectado en /orders → "
                    f"frontend_total={comparison.get('frontend_total')} | "
                    f"backend_total={comparison.get('backend_total')} | "
                    f"frontend_shipping={comparison.get('frontend_shipping_cost')} | "
                    f"backend_shipping={comparison.get('backend_shipping_cost')} | "
                    f"frontend_discount_code={comparison.get('frontend_discount_code')} | "
                    f"backend_discount_code={comparison.get('backend_discount_code')} | "
                    f"frontend_discount_percent={comparison.get('frontend_discount_percent')} | "
                    f"backend_discount_percent={comparison.get('backend_discount_percent')} | "
                    f"line_differences={comparison.get('line_differences')}"
                )
            else:
                logger.info(
                    "Checkout alineado en /orders → "
                    f"backend_total={comparison.get('backend_total')} | "
                    f"backend_shipping={comparison.get('backend_shipping_cost')} | "
                    f"backend_discount_code={comparison.get('backend_discount_code')} | "
                    f"backend_discount_percent={comparison.get('backend_discount_percent')}"
                )

            user = Users.query.get(current_user['user_id'])
            if not user:
                db.session.rollback()
                return jsonify({"message": "User not found"}), 404

            new_order, created = _finalize_order_from_checkout_quote(
                user=user,
                checkout_quote=checkout_quote,
                customer_snapshot=customer_snapshot,
                checkout_session=checkout_session
            )

            response = jsonify({
                "data": new_order.serialize(),
                "message": "Order created successfully." if created else "Order already created for this payment intent."
            })
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
            return response, 201 if created else 200

            if payment_intent_id:
                checkout_session = CheckoutSessions.query.filter_by(
                    payment_intent_id=payment_intent_id,
                    user_id=current_user['user_id']
                ).first()

                if not checkout_session:
                    return jsonify({"message": "Checkout session not found for this payment intent."}), 409

                if checkout_session.status == "order_created" and checkout_session.order_id:
                    existing_order = Orders.query.filter_by(
                        id=checkout_session.order_id,
                        user_id=current_user['user_id']
                    ).first()
                    if existing_order:
                        response = jsonify({
                            "data": existing_order.serialize(),
                            "message": "Order already created for this payment intent."
                        })
                        response.headers['Access-Control-Allow-Origin'] = '*'
                        response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
                        return response, 200

                import stripe
                stripe.api_key = os.getenv('STRIPE_SECRET_KEY')
                intent = stripe.PaymentIntent.retrieve(payment_intent_id)
                checkout_session.status = _normalize_checkout_session_status(intent.get("status"))

                if checkout_session.status != "paid":
                    db.session.commit()
                    return jsonify({"message": "PaymentIntent is not completed yet."}), 409

                if not checkout_session.quote_snapshot or not checkout_session.quote_snapshot.get("lines"):
                    return jsonify({"message": "Checkout snapshot not available for this payment intent."}), 409

                checkout_quote = checkout_session.quote_snapshot
                order_details = _build_order_details_from_checkout_quote(checkout_quote)
                if checkout_session.customer_snapshot:
                    customer_snapshot = {
                        **checkout_session.customer_snapshot,
                        **customer_snapshot
                    }
            else:
                quote_request_data = {
                    **data,
                    "products": None
                }
                checkout_quote = _build_checkout_quote_from_request(current_user, quote_request_data)
                if not checkout_quote["lines"]:
                    return jsonify({"message": "Cart is empty"}), 400
                order_details = _build_order_details_from_checkout_quote(checkout_quote)

            comparison = _build_checkout_comparison_from_request(checkout_quote, data)

            if comparison.get("has_difference"):
                logger.warning(
                    "Checkout mismatch detectado en /orders → "
                    f"frontend_total={comparison.get('frontend_total')} | "
                    f"backend_total={comparison.get('backend_total')} | "
                    f"frontend_shipping={comparison.get('frontend_shipping_cost')} | "
                    f"backend_shipping={comparison.get('backend_shipping_cost')} | "
                    f"frontend_discount_code={comparison.get('frontend_discount_code')} | "
                    f"backend_discount_code={comparison.get('backend_discount_code')} | "
                    f"frontend_discount_percent={comparison.get('frontend_discount_percent')} | "
                    f"backend_discount_percent={comparison.get('backend_discount_percent')} | "
                    f"line_differences={comparison.get('line_differences')}"
                )
            else:
                logger.info(
                    "Checkout alineado en /orders → "
                    f"backend_total={comparison.get('backend_total')} | "
                    f"backend_shipping={comparison.get('backend_shipping_cost')} | "
                    f"backend_discount_code={comparison.get('backend_discount_code')} | "
                    f"backend_discount_percent={comparison.get('backend_discount_percent')}"
                )

            customer_firstname = _get_customer_value(data, customer_snapshot, 'firstname')
            customer_lastname = _get_customer_value(data, customer_snapshot, 'lastname')
            customer_phone = _get_customer_value(data, customer_snapshot, 'phone')
            customer_shipping_address = _get_customer_value(data, customer_snapshot, 'shipping_address')
            customer_shipping_city = _get_customer_value(data, customer_snapshot, 'shipping_city')
            customer_shipping_postal_code = _get_customer_value(data, customer_snapshot, 'shipping_postal_code')
            customer_billing_address = _get_customer_value(data, customer_snapshot, 'billing_address')
            customer_billing_city = _get_customer_value(data, customer_snapshot, 'billing_city')
            customer_billing_postal_code = _get_customer_value(data, customer_snapshot, 'billing_postal_code')
            customer_cif = _get_customer_value(data, customer_snapshot, 'CIF')

            # Crear la orden inicialmente sin total_amount definitivo
            new_order = Orders(
                user_id=current_user['user_id'],
                total_amount=0,  # Temporalmente 0, lo recalcularemos
                locator=Orders.generate_locator(),
                order_status="pendiente"
            )
            db.session.add(new_order)
            db.session.flush()  # Nos da el id de la orden

            # Crear los detalles de la orden y calcular subtotal
            subtotal = 0.0
            discount_percent = float(checkout_quote.get('discount_percent') or 0)
            discount_code = checkout_quote.get('discount_code') or None

            for detail in order_details:
                precio_recalculado = float(detail.get('precio_total') or 0.0)
                existing_detail = OrderDetails.query.filter_by(
                    order_id=new_order.id,
                    product_id=detail['producto_id'],
                    alto=detail.get('alto'),
                    ancho=detail.get('ancho'),
                    anclaje=detail.get('anclaje'),
                    color=detail.get('color'),
                    screw_option=detail.get('screw_option') or DEFAULT_CONFIGURATOR_SCREW_OPTION,
                ).first()

                if existing_detail:
                    logger.info(f"Detalle ya existente: {existing_detail.serialize()}")
                    existing_detail.quantity += detail['quantity']
                    existing_detail.precio_total = precio_recalculado  
                    subtotal += precio_recalculado * detail['quantity']
                    continue


                # Crear detalle usando la línea canónica ya validada por backend
                new_detail = OrderDetails(
                    order_id=new_order.id,
                    product_id=detail['producto_id'],
                    quantity=detail['quantity'],
                    alto=detail.get('alto'),
                    ancho=detail.get('ancho'),
                    anclaje=detail.get('anclaje'),
                    color=detail.get('color'),
                    screw_option=detail.get('screw_option') or DEFAULT_CONFIGURATOR_SCREW_OPTION,
                    screw_length_mm=detail.get('screw_length_mm'),
                    screw_supplement=detail.get('screw_supplement', 0.0),
                    precio_total=precio_recalculado,
                    firstname=customer_firstname,
                    lastname=customer_lastname,
                    shipping_address=customer_shipping_address,
                    shipping_city=customer_shipping_city,
                    shipping_postal_code=customer_shipping_postal_code,
                    billing_address=customer_billing_address,
                    billing_city=customer_billing_city,
                    billing_postal_code=customer_billing_postal_code,
                    CIF=customer_cif,
                    shipping_type=detail.get('shipping_type'),
                    shipping_cost=detail.get('shipping_cost')
                )

                db.session.add(new_detail)
                subtotal += precio_recalculado * detail.get("quantity", 1)


            # El envío global del pedido sale de la quote canónica backend.
            shipping_cost = float(checkout_quote["shipping_cost"])

            backend_total = float(checkout_quote["total_amount"])

            # Calculamos el total bruto del pedido (producto + envío)
            #    Este subtotal ya incluye IVA en tu flujo actual
            gross_sum = subtotal + float(shipping_cost or 0.0)

            # El descuento mostrado en factura sale de la quote canónica backend.
            discount_value_iva = round(float(checkout_quote["discount_amount"]), 2)

            # 🔹 Guardamos en la BD los valores autoritativos del backend
            new_order.discount_code = discount_code
            new_order.discount_value = discount_value_iva
            new_order.shipping_cost = round(float(shipping_cost or 0.0), 2)
            new_order.total_amount = round(backend_total, 2)

            # Logging detallado para depuración contable
            logger.info(
                f"🧾 Cálculo final autoritativo backend → "
                f"Bruto: {gross_sum:.2f} € | Descuento: {discount_value_iva:.2f} € | "
                f"Envío: {shipping_cost:.2f} € | Total guardado: {backend_total:.2f} €"
            )

            if checkout_session:
                if customer_snapshot:
                    checkout_session.customer_snapshot = customer_snapshot
                checkout_session.order_id = new_order.id
                checkout_session.status = "order_created"

            db.session.commit()

            # Intentar actualizar datos del usuario sin bloquear la compra
            try:
                user = Users.query.get(current_user['user_id'])
                if user:
                    updated = False

                    # Solo completar campos vacíos con datos del pedido
                    if not user.firstname and customer_firstname:
                        user.firstname = customer_firstname
                        updated = True
                    if not user.lastname and customer_lastname:
                        user.lastname = customer_lastname
                        updated = True
                    if not user.shipping_address and customer_shipping_address:
                        user.shipping_address = customer_shipping_address
                        updated = True
                    if not user.shipping_city and customer_shipping_city:
                        user.shipping_city = customer_shipping_city
                        updated = True
                    if not user.shipping_postal_code and customer_shipping_postal_code:
                        user.shipping_postal_code = customer_shipping_postal_code
                        updated = True
                    if not user.billing_address and customer_billing_address:
                        user.billing_address = customer_billing_address
                        updated = True
                    if not user.billing_city and customer_billing_city:
                        user.billing_city = customer_billing_city
                        updated = True
                    if not user.billing_postal_code and customer_billing_postal_code:
                        user.billing_postal_code = customer_billing_postal_code
                        updated = True
                    if not user.CIF and customer_cif:
                        user.CIF = customer_cif
                        updated = True

                    # Guardar cambios solo si hay algo nuevo
                    if updated:
                        db.session.commit()
                        logger.info("Datos del usuario %s actualizados desde la compra", user.id)

            except Exception as e:
                db.session.rollback()
                logger.error(f"Error al actualizar datos del usuario: {str(e)}")

            # Generar la factura
            try:
                invoice_number = Invoices.generate_next_invoice_number()
                pdf_filename = f"invoice_{invoice_number}.pdf"
                file_path = os.path.join(current_app.config['INVOICE_FOLDER'], pdf_filename)
                pdf_path = f"/api/download-invoice/{pdf_filename}"
                os.makedirs(current_app.config['INVOICE_FOLDER'], exist_ok=True)

                pdf_buffer = BytesIO()
                pdf = canvas.Canvas(pdf_buffer, pagesize=A4)

                # Agregar logo
                image_url = "https://res.cloudinary.com/dewanllxn/image/upload/v1740167674/logo_uxlqof.png"
                pdf.drawImage(image_url, 300, 750, width=250, height=64)

                # Información de la factura
                pdf.setTitle(f"Factura_{invoice_number}")
                pdf.setFont("Helvetica-Bold", 12)
                pdf.drawString(50, 800, f"Factura No: {invoice_number}")

                pdf.setFont("Helvetica", 10)
                fecha_emision = datetime.now().strftime("%d/%m/%Y")
                pdf.drawString(50, 780, f"Fecha: {fecha_emision}")

                # Información del proveedor
                pdf.setFont("Helvetica-Bold", 12)
                pdf.drawString(400, 700, "PROVEEDOR")
                pdf.setFont("Helvetica", 10)
                pdf.drawString(400, 680, "Sergio Arias Fernández")
                pdf.drawString(400, 665, "05703874N")
                pdf.drawString(400, 650, "Francisco Fernández Ordoñez 32")
                pdf.drawString(400, 635, "13170 Miguelturra")
                pdf.drawString(400, 620, "634112604")

                # Información del cliente
                pdf.setFont("Helvetica-Bold", 12)
                pdf.drawString(50, 700, "CLIENTE")
                pdf.setFont("Helvetica", 10)
                pdf.drawString(50, 680, f"{customer_firstname or ''} {customer_lastname or ''}".strip())
                pdf.drawString(50, 665, f"{customer_billing_address or ''}, {customer_billing_city or ''} ({customer_billing_postal_code or ''})")
                pdf.drawString(50, 650, f"{customer_cif or ''}")
                pdf.drawString(50, 635, f"{customer_phone or 'No proporcionado'}")

                # Dirección de envío
                pdf.setFont("Helvetica-Bold", 12)
                pdf.drawString(50, 580, "Dirección de Envío")
                pdf.setFont("Helvetica", 10)

                # Verificar si la dirección de envío es igual a la de facturación o está vacía
                if not customer_shipping_address or customer_shipping_address == customer_billing_address:
                    pdf.drawString(50, 560, "La misma que la de facturación")
                else:
                    pdf.drawString(50, 560, f"{customer_shipping_address or ''}, {customer_shipping_city or ''} ({customer_shipping_postal_code or ''})")

                # Detalles del pedido
                pdf.setFont("Helvetica-Bold", 12)
                pdf.drawString(50, 510, "Detalles del Pedido")
                pdf.setFont("Helvetica", 10)

                from collections import defaultdict

                COLOR_LABELS = {
                    "satinado_blanco": "Blanco liso",
                    "satinado_negro": "Negro liso",
                    "satinado_gris": "Gris medio liso",
                    "satinado_verde": "Verde carruajes liso",

                    "forja_negro": "Negro forja",
                    "forja_gris": "Gris acero forja",
                    "forja_marron": "Marrón castaño forja",
                    "forja_azul": "Azul forja",
                    "forja_verde": "Verde bronce forja",
                    "forja_dorado": "Dorado forja",

                    # compatibilidad pedidos antiguos
                    "blanco": "Blanco",
                    "negro": "Negro",
                    "gris": "Gris",
                    "marrón": "Marrón",
                    "verde": "Verde"
                }

                data_table = [["Prod.", "Alto", "Ancho", "Anc.", "Col.", "Ud.", "Importe (€)"]]

                # Agrupar productos iguales
                grouped_details = defaultdict(lambda: {"quantity": 0, "precio_unitario": 0.0})

                for detail in order_details:
                    key = (
                        detail['producto_id'],
                        detail.get('alto'),
                        detail.get('ancho'),
                        detail.get('anclaje'),
                        detail.get('color')
                    )
                    grouped_details[key]["quantity"] += detail.get("quantity", 1)
                    grouped_details[key]["precio_unitario"] = float(detail["precio_total"])

                # Añadir filas agrupadas a la tabla
                for (producto_id, alto, ancho, anclaje, color), values in grouped_details.items():
                    prod = Products.query.get(producto_id)
                    cantidad = values["quantity"]
                    precio_unitario = values["precio_unitario"]
                    importe_total = precio_unitario * cantidad

                    row = [
                        prod.nombre[:24] if prod else "Desconocido",
                        f"{alto} cm",
                        f"{ancho} cm",
                        (anclaje[:20] if anclaje else ''),
                        COLOR_LABELS.get(color, color)[:18] if color else '',
                        str(cantidad),
                        f"{importe_total:.2f}"
                    ]
                    data_table.append(row)



                # Crear la tabla
                table = Table(data_table, colWidths=[4*cm, 1.5*cm, 1.5*cm, 4.2*cm, 3.2*cm, 1*cm, 2.3*cm])
                table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.Color(1, 0.196, 0.302)),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ]))
                y_position = 480
                table.wrapOn(pdf, 50, y_position)
                table_height = table._height
                table.drawOn(pdf, 50, y_position - table_height)

                totals_y_position = y_position - table_height - 30
                if (totals_y_position < 50):
                    pdf.showPage()
                    totals_y_position = 750

                # Totales (basados en el total real con descuento aplicado)
                total = new_order.total_amount
                base_total = total / 1.21
                iva_calculado = total - base_total
                base_envio = new_order.shipping_cost / 1.21
                base_productos = base_total - base_envio

                # DEBUG - Verifica valores reales antes de escribir el PDF
                print("🧾 DEBUG FACTURA")
                print("Subtotal productos:", subtotal)
                print("Coste de envío:", shipping_cost)
                print("Descuento aplicado:", new_order.discount_value)
                print("Total final (con envío y descuento):", total)
                print("Base imponible total:", base_total)
                print("Base envío:", base_envio)
                print("Base productos:", base_productos)
                print("IVA calculado:", iva_calculado)

                # --- Bloque visual y contable optimizado ---
                pdf.setFont("Helvetica-Bold", 11)
                pdf.drawString(50, totals_y_position, "DETALLE FISCAL")
                pdf.setFont("Helvetica", 10)

                # Bloque de bases e IVA
                pdf.drawString(50, totals_y_position - 15, f"Base imponible productos: {base_productos:.2f} €")
                pdf.drawString(50, totals_y_position - 30, f"Base imponible envío: {base_envio:.2f} €")

                pdf.setStrokeColor(colors.black)
                pdf.line(50, totals_y_position - 35, 200, totals_y_position - 35)

                pdf.drawString(50, totals_y_position - 50, f"Base imponible total: {base_total:.2f} €")
                pdf.drawString(50, totals_y_position - 65, f"IVA (21%): {iva_calculado:.2f} €")

                pdf.line(50, totals_y_position - 70, 200, totals_y_position - 70)

                subtotal_con_iva = base_total + iva_calculado
                pdf.setFont("Helvetica-Bold", 10)
                pdf.drawString(50, totals_y_position - 85, f"Subtotal (IVA incl.): {subtotal_con_iva:.2f} €")

                # Descuento comercial
                if new_order.discount_value and new_order.discount_value > 0:
                    pdf.setFont("Helvetica-Bold", 11)
                    pdf.setFillColor(colors.green)
                    pdf.drawString(50, totals_y_position - 100,
                                f"Descuento comercial ({discount_code or ''} {discount_percent:.0f}%): -{new_order.discount_value:.2f} €")
                    pdf.setFillColor(colors.black)

                pdf.line(50, totals_y_position - 105, 200, totals_y_position - 105)

                # Total final
                pdf.setFont("Helvetica-Bold", 12)
                pdf.drawString(50, totals_y_position - 120, f"TOTAL A PAGAR: {total:.2f} €")

                # Información adicional
                pdf.setFont("Helvetica", 10)
                if new_order.shipping_cost == 59:
                    envio_text = "Tarifa A (59 €)"
                elif shipping_cost == 99:
                    envio_text = "Tarifa B (99 €)"
                elif shipping_cost == 21:
                    envio_text = "Estándar (21 €)"
                else:
                    envio_text = "Gratuito"

                pdf.drawString(50, totals_y_position - 140, f"Tipo de envío: {envio_text}")
                if discount_code:
                    pdf.drawString(50, totals_y_position - 155, f"Código descuento: {discount_code}")


                # Guardar el PDF
                pdf.save()
                pdf_buffer.seek(0)
                with open(file_path, "wb") as f:
                    f.write(pdf_buffer.getvalue())

                # Guardar la factura
                new_invoice = Invoices(
                    invoice_number=invoice_number,
                    order_id=new_order.id,
                    pdf_path=pdf_path,
                    client_name=f"{customer_firstname or ''} {customer_lastname or ''}".strip(),
                    client_address=customer_billing_address or "",
                    client_cif=customer_cif or "",
                    client_phone=customer_phone or "",
                    amount=new_order.total_amount,
                    order_details=[detail.serialize() for detail in new_order.order_details]
                )
                db.session.add(new_invoice)
                new_order.invoice_number = invoice_number
                db.session.commit()

                # Enviar el correo con la factura
                email_sent = send_email(
                    subject=f"Factura de tu pedido #{invoice_number}",
                    recipients=[current_user['email'], current_app.config['MAIL_USERNAME']], # <--- current_app.config aquí
                    body=f"Hola {(customer_firstname or '').strip()} {(customer_lastname or '').strip()},\n\nAdjuntamos la factura {invoice_number} de tu compra.\n\nGracias por tu confianza.",
                    attachment_path=file_path
                )

                if not email_sent:
                    logger.error(f"Error al enviar el correo con la factura {invoice_number}.")
                else:
                    logger.info(f"Correo enviado correctamente con la factura {invoice_number}.")

                # Crear la respuesta con encabezados CORS
                response = jsonify({
                    "data": new_order.serialize(),
                    "message": "Order created successfully."
                })
                response.headers['Access-Control-Allow-Origin'] = '*'
                response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
                return response, 201

            except Exception as e:
                db.session.rollback()
                logger.error(f"Error al generar la factura: {str(e)}")
                return jsonify({"message": "An error occurred while generating the invoice.", "error": str(e)}), 500

        except CustomerSnapshotValidationError as e:
            db.session.rollback()
            logger.warning(
                "Datos de cliente invalidos al cerrar checkout en /orders: field=%s",
                e.field,
            )
            return jsonify(e.to_dict()), 400

        except ValueError as e:
            db.session.rollback()
            logger.error(f"Error validando checkout en /orders: {str(e)}")
            return jsonify({"message": str(e)}), 400

        except SQLAlchemyError as e:
            db.session.rollback()
            logger.error(f"Error al crear la orden: {str(e)}")
            return jsonify({"message": "No hemos podido crear el pedido en este momento."}), 500

        except Exception as e:
            db.session.rollback()
            logger.exception("Error inesperado al cerrar la orden: %s", str(e))
            return jsonify({"message": "No hemos podido crear el pedido en este momento."}), 500


def _order_has_locked_economics(order):
    return order_has_locked_economics(
        order,
        has_checkout_session=CheckoutSessions.query.filter_by(order_id=order.id).first() is not None,
        has_invoice=Invoices.query.filter_by(order_id=order.id).first() is not None,
    )


@api.route('/orders/<int:order_id>', methods=['GET', 'PUT', 'DELETE'])
@jwt_required()
def handle_order(order_id):
    current_user = get_jwt_identity()
    # 🔑 Admin puede ver cualquiera, usuarios solo los suyos
    if current_user.get("is_admin"):
        order = Orders.query.get(order_id)
    else:
        order = Orders.query.filter_by(id=order_id, user_id=current_user['user_id']).first()

    if not order:
        return jsonify({"message": "Order not found or not authorized"}), 404

    if request.method == 'GET':
        response = jsonify(order.serialize())
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
        return response, 200

    if request.method == 'PUT':
        if not current_user.get("is_admin"):
            return jsonify({"message": "Access forbidden: Admins only"}), 403

        data = request.get_json() or {}
        next_status = None

        old_order_status = order.order_status
        old_estimated_delivery_at = order.estimated_delivery_at
        old_estimated_delivery_note = order.estimated_delivery_note

        if "order_status" in data:
            try:
                next_status = normalize_order_status(data.get("order_status"))
            except ValueError as error:
                return jsonify({"message": str(error)}), 400
            if order_contains_design_service(order) and next_status != "pendiente":
                return jsonify({"message": "Las solicitudes de diseño no usan estados logísticos."}), 409

        if "estimated_delivery_at" in data:
            date_str = data.get("estimated_delivery_at")
            if date_str in ("", False, None):
                order.estimated_delivery_at = None
            else:
                try:
                    y, m, d = map(int, str(date_str).split("-"))
                    order.estimated_delivery_at = date(y, m, d)
                except Exception:
                    return jsonify({"message": "Invalid date format. Use YYYY-MM-DD"}), 400

        if "estimated_delivery_note" in data:
            order.estimated_delivery_note = data.get("estimated_delivery_note") or ""

        reason = data.get('delivery_change_reason')
        if reason is not None and (not isinstance(reason, str) or len(reason) > 255):
            return jsonify({'message': 'Invalid delivery change reason.'}), 400
        record_delivery_date_change(
            db.session, order, old_estimated_delivery_at, source='admin_api',
            actor=str(current_user['user_id']), reason=reason,
        )

        if next_status is not None:
            if old_order_status != 'embalaje' and next_status == 'embalaje':
                try:
                    process_paint_consumption(db.session, order.id, actor=f"admin-api:{current_user['user_id']}", entering_packaging=True)
                except (ValueError, IntegrityError):
                    db.session.rollback()
                    return jsonify({"message": "No se pudo completar la transición de pintura."}), 409
            order.order_status = next_status

        change = _order_update_email_change(
            old_order_status=old_order_status,
            old_estimated_delivery_at=old_estimated_delivery_at,
            old_estimated_delivery_note=old_estimated_delivery_note,
            order=order,
        )

        try:
            db.session.commit()
            _send_order_update_email_post_commit(order=order, change=change)
            response = jsonify(order.serialize())
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
            return response, 200
        except SQLAlchemyError as e:
            db.session.rollback()
            return jsonify({"message": "An error occurred while updating the order.", "error": str(e)}), 500

    if request.method == 'DELETE':
        if not current_user.get("is_admin"):
            return jsonify({"message": "Access forbidden: Admins only"}), 403

        if _order_has_locked_economics(order):
            return jsonify({"message": "Los pedidos pagados o facturados no pueden eliminarse."}), 409

        try:
            db.session.delete(order)
            db.session.commit()
            response = jsonify({"message": "Order deleted successfully."})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
            return response, 200
        except SQLAlchemyError as e:
            db.session.rollback()
            return jsonify({"message": "An error occurred while deleting the order.", "error": str(e)}), 500


@api.route('/admin/orders/<int:order_id>/issue-invoice', methods=['POST'])
@jwt_required()
def admin_issue_invoice_for_order(order_id):
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    request_data = request.get_json(silent=True) or {}
    if not isinstance(request_data, dict):
        return jsonify({
            "message": "El cuerpo de la peticion debe ser un objeto JSON.",
            "code": "INVALID_REQUEST_BODY",
        }), 400
    if request_data:
        return jsonify({
            "message": "No se aceptan datos fiscales en esta ruta.",
            "code": "INVOICE_BODY_NOT_ALLOWED",
        }), 400

    order = Orders.query.get(order_id)
    if not order:
        return jsonify({
            "message": "Order not found",
            "code": "ORDER_NOT_FOUND",
        }), 404

    confirmation_context, invoiceability_error = _select_invoice_confirmation_context_for_invoice(order)
    if invoiceability_error:
        return jsonify({
            "message": invoiceability_error,
            "code": "ORDER_NOT_INVOICEABLE",
        }), 409

    try:
        result = issue_invoice_for_order(
            db_session=db.session,
            order_id=order.id,
            confirmation_context=confirmation_context,
            issuer=_build_invoice_issuer_from_config(),
            actor=_invoice_admin_actor(current_user),
            source="manual",
        )
        return jsonify(_serialize_admin_issued_invoice(
            result.invoice,
            already_existed=not result.created,
        )), 200
    except InvoiceIssueError:
        logger.warning("Invoice issue requested for missing order_id=%s", order_id)
        return jsonify({
            "message": "Order not found",
            "code": "ORDER_NOT_FOUND",
        }), 404
    except InvoiceSnapshotValidationError:
        logger.exception("Invalid invoice snapshot for order_id=%s", order_id)
        return jsonify({
            "message": "No se puede emitir la factura para este pedido.",
            "code": "INVOICE_SNAPSHOT_INVALID",
        }), 422
    except InvoiceNumberError:
        logger.exception("Invoice number allocation failed for order_id=%s", order_id)
        return jsonify({
            "message": "No se ha podido reservar un numero de factura.",
            "code": "INVOICE_NUMBER_UNAVAILABLE",
        }), 409
    except Exception:
        logger.exception("Unexpected error issuing invoice for order_id=%s", order_id)
        return jsonify({
            "message": "No se ha podido emitir la factura.",
            "code": "INVOICE_ISSUE_FAILED",
        }), 500


@api.route('/admin/orders/<int:order_id>/run-invoice-workflow', methods=['POST'])
@jwt_required()
def admin_run_invoice_workflow_for_order(order_id):
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    request_data = request.get_json(silent=True) or {}
    if not isinstance(request_data, dict):
        return jsonify({
            "message": "El cuerpo de la peticion debe ser un objeto JSON.",
            "code": "INVALID_REQUEST_BODY",
        }), 400
    if request_data:
        return jsonify({
            "message": "No se aceptan datos documentales en esta ruta.",
            "code": "INVOICE_WORKFLOW_BODY_NOT_ALLOWED",
        }), 400

    order = Orders.query.get(order_id)
    if not order:
        return jsonify({
            "message": "Order not found",
            "code": "ORDER_NOT_FOUND",
        }), 404

    confirmation_context, invoiceability_error = _select_invoice_confirmation_context_for_invoice(order)
    if invoiceability_error:
        return jsonify({
            "message": invoiceability_error,
            "code": "ORDER_NOT_INVOICEABLE",
        }), 409

    try:
        invoice_folder = current_app.config.get("INVOICE_FOLDER") or os.getenv("INVOICE_FOLDER")
        if not invoice_folder:
            raise InvoiceWorkflowConfigurationError("Missing INVOICE_FOLDER configuration.")

        result = run_invoice_workflow_for_order(
            order.id,
            issuer=_build_invoice_issuer_from_config(),
            confirmation_context=confirmation_context,
            actor=_invoice_admin_actor(current_user),
            invoice_output_dir=invoice_folder,
            mailer=FlaskMailInvoiceAdapter(mail),
            db_session=db.session,
            logger=logger,
        )

        status_code = 200 if result.completed else 409
        return jsonify(result.to_dict()), status_code
    except InvoiceSnapshotValidationError:
        db.session.rollback()
        logger.exception("Invalid invoice workflow configuration for order_id=%s", order_id)
        return jsonify({
            "message": "La configuracion fiscal de facturacion no es valida.",
            "code": "INVOICE_WORKFLOW_CONFIGURATION_INVALID",
        }), 422
    except InvoiceWorkflowConfigurationError:
        db.session.rollback()
        logger.exception("Missing invoice workflow configuration for order_id=%s", order_id)
        return jsonify({
            "message": "La configuracion documental no esta completa.",
            "code": "INVOICE_WORKFLOW_CONFIGURATION_MISSING",
        }), 422
    except Exception:
        db.session.rollback()
        logger.exception("Unexpected invoice workflow error for order_id=%s", order_id)
        return jsonify({
            "message": "No se ha podido ejecutar el flujo documental de factura.",
            "code": "INVOICE_WORKFLOW_FAILED",
        }), 500


@api.route('/admin/work-order/<int:order_id>', methods=['GET'])
@jwt_required()
def download_work_order(order_id):
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    try:
        order = Orders.query.options(
            joinedload(Orders.order_details).joinedload(OrderDetails.product)
        ).filter_by(id=order_id).first()

        if not order:
            return jsonify({"message": "Order not found"}), 404
        if order_contains_design_service(order):
            return jsonify({"message": "El diseño previo no genera orden de trabajo de fabricación."}), 409

        pdf_bytes = generate_work_order_pdf(order)
        locator = (order.locator or f"pedido-{order.id}").strip()
        safe_locator = "".join(
            char for char in locator if char.isalnum() or char in ("-", "_")
        ) or f"pedido-{order.id}"

        return send_file(
            BytesIO(pdf_bytes),
            mimetype='application/pdf',
            as_attachment=True,
            download_name=f"parte-trabajo-{safe_locator}.pdf"
        )
    except Exception:
        logger.exception("Error generating work order PDF for order_id=%s", order_id)
        return jsonify({"message": "No se pudo generar el parte de trabajo."}), 500


@api.route('/orders/<int:order_id>/estimated-delivery', methods=['GET'])
@jwt_required()
def get_estimated_delivery(order_id):
    current_user = get_jwt_identity()

    order = db.session.execute(
        db.select(Orders).where(Orders.id == order_id)
    ).scalar()

    if not order:
        return jsonify({"message": "Order not found"}), 404

    # Autorización
    if not (current_user.get("is_admin") or order.user_id == current_user['user_id']):
        return jsonify({"message": "Not authorized"}), 403

    return jsonify({
        "order_id": order.id,
        "estimated_delivery_at": order.estimated_delivery_at.isoformat() if order.estimated_delivery_at else None,
        "estimated_delivery_note": order.estimated_delivery_note
    }), 200


@api.route('/orders/<int:order_id>/estimated-delivery', methods=['PATCH'])
@jwt_required()
def set_estimated_delivery(order_id):
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    order = db.session.execute(
        db.select(Orders).where(Orders.id == order_id)
    ).scalar()

    if not order:
        return jsonify({"message": "Order not found"}), 404

    data = request.get_json() or {}
    old_order_status = order.order_status
    old_estimated_delivery_at = order.estimated_delivery_at
    old_estimated_delivery_note = order.estimated_delivery_note
    date_str = data.get("estimated_delivery_at")  # "YYYY-MM-DD" o None
    note = data.get("estimated_delivery_note")    # str o None

    # Fecha: setear o limpiar
    if date_str is not None:
        if date_str == "" or date_str is False:
            order.estimated_delivery_at = None
        else:
            try:
                y, m, d = map(int, date_str.split("-"))
                order.estimated_delivery_at = date(y, m, d)
            except Exception:
                return jsonify({"message": "Invalid date format. Use YYYY-MM-DD"}), 400

    # Nota: setear o limpiar
    order.estimated_delivery_note = note if (note or note == "") else order.estimated_delivery_note

    reason = data.get('delivery_change_reason')
    if reason is not None and (not isinstance(reason, str) or len(reason) > 255):
        return jsonify({'message': 'Invalid delivery change reason.'}), 400
    record_delivery_date_change(
        db.session, order, old_estimated_delivery_at, source='admin_api',
        actor=str(current_user['user_id']), reason=reason,
    )

    db.session.commit()
    _send_order_update_email_post_commit(
        order=order,
        change=_order_update_email_change(
            old_order_status=old_order_status,
            old_estimated_delivery_at=old_estimated_delivery_at,
            old_estimated_delivery_note=old_estimated_delivery_note,
            order=order,
        ),
    )

    return jsonify({
        "message": "Estimated delivery updated",
        "order_id": order.id,
        "estimated_delivery_at": order.estimated_delivery_at.isoformat() if order.estimated_delivery_at else None,
        "estimated_delivery_note": order.estimated_delivery_note
    }), 200


@api.route('/orderdetails', methods=['POST'])
@jwt_required()
def add_order_details():
    data = request.get_json()  
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    try:
        added_details = []
        shipping_assigned = False 

        for detail in data:
            order = db.session.get(Orders, detail["order_id"])
            if not order:
                raise ValueError("Pedido no encontrado.")
            if _order_has_locked_economics(order):
                db.session.rollback()
                return jsonify({"message": "No se pueden modificar líneas de un pedido pagado o facturado."}), 409
            assert_order_accepts_physical_detail(order)
            # Verifica si el detalle ya existe
            existing_detail = OrderDetails.query.filter_by(
                order_id=detail['order_id'],
                product_id=detail['product_id'],
                alto=detail.get('alto'),
                ancho=detail.get('ancho'),
                anclaje=detail.get('anclaje'),
                color=detail.get('color'),
                screw_option=detail.get('screw_option') or DEFAULT_CONFIGURATOR_SCREW_OPTION,
            ).first()
            if existing_detail:
                continue  # Saltar si ya existe

            prod = Products.query.get(detail['producto_id'])

            price_quote = build_configured_reja_quote(
                alto_cm=detail.get('alto'),
                ancho_cm=detail.get('ancho'),
                precio_m2=prod.precio_rebajado or prod.precio,
                anclaje=detail.get('anclaje'),
                color=detail.get('color'),
                screw_option=detail.get('screw_option'),
            )
            precio_recalculado = price_quote["unit_price"]

            # Recoger el coste de envío enviado desde el frontend
            shipping_cost = float(detail.get('shipping_cost') or 0)

            # Solo permitir que una línea reciba el coste de envío
            if shipping_assigned or shipping_cost == 0:
                shipping_cost = 0
            else:
                shipping_assigned = True

            new_detail = OrderDetails(
                order_id=detail['order_id'],
                product_id=detail['product_id'],
                quantity=detail['quantity'],
                alto=detail.get('alto'),
                ancho=detail.get('ancho'),
                anclaje=price_quote["anclaje"],
                color=price_quote["color"],
                screw_option=price_quote["screw_option"],
                screw_length_mm=price_quote["screw_length_mm"],
                screw_supplement=price_quote["screw_supplement"],
                precio_total=precio_recalculado,
                firstname=detail.get('firstname'),
                lastname=detail.get('lastname'),
                shipping_address=detail.get('shipping_address'),
                shipping_city=detail.get('shipping_city'),
                shipping_postal_code=detail.get('shipping_postal_code'),
                billing_address=detail.get('billing_address'),
                billing_city=detail.get('billing_city'),
                billing_postal_code=detail.get('billing_postal_code'),
                CIF=detail.get('CIF'),
                shipping_type=detail.get('shipping_type'),
                shipping_cost=shipping_cost
            )

            db.session.add(new_detail)
            added_details.append(new_detail)

        db.session.commit()
        return jsonify([detail.serialize() for detail in added_details]), 201

    except ValueError as e:
        db.session.rollback()
        return jsonify({"message": str(e)}), 400
    except SQLAlchemyError as e:
        db.session.rollback()
        return jsonify({
            "message": "An error occurred while adding order details.",
            "error": str(e)
        }), 500


@api.route('/orderdetails', methods=['GET'])
@jwt_required()
def get_order_details():
    current_user = get_jwt_identity()
    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    # 🔥 Parámetros de paginación y orden
    start = request.args.get('_start', type=int, default=0)
    end = request.args.get('_end', type=int, default=10)
    sort = request.args.get('_sort', default='id')
    order = request.args.get('_order', default='DESC').upper()

    # 🔥 Ordenar siempre por ID descendente por defecto
    if sort == 'id':
        order = 'DESC'

    sort_col = getattr(OrderDetails, sort, OrderDetails.id)

    query = OrderDetails.query.order_by(
        sort_col.desc() if order == 'DESC' else sort_col.asc()
    )

    total_count = query.count()

    # 🔥 Paginación
    if start is not None and end is not None and end > start:
        query = query.offset(start).limit(end - start)

    order_details = query.all()
    results = [detail.serialize() for detail in order_details]

    response = jsonify(results)
    response.headers['X-Total-Count'] = str(total_count)
    response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
    response.headers['Access-Control-Allow-Origin'] = '*'
    return response, 200


@api.route('/orderdetails/<int:detail_id>', methods=['GET', 'DELETE'])
@jwt_required()
def handle_order_detail(detail_id):
    current_user = get_jwt_identity()

    # 🔑 Buscar detalle
    detail = OrderDetails.query.get(detail_id)
    if not detail:
        return jsonify({"message": "OrderDetail not found"}), 404

    # 🔒 Solo admin puede ver/borrar cualquier detalle
    if not current_user.get("is_admin"):
        # Comprobar que es suyo
        if not detail.order or detail.order.user_id != current_user['user_id']:
            return jsonify({"message": "Access forbidden"}), 403

    if request.method == 'GET':
        response = jsonify(detail.serialize())
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'
        return response, 200

    if request.method == 'DELETE':
        if not current_user.get("is_admin"):
            return jsonify({"message": "Access forbidden: Admins only"}), 403

        if _order_has_locked_economics(detail.order):
            return jsonify({"message": "No se pueden modificar líneas de un pedido pagado o facturado."}), 409

        try:
            db.session.delete(detail)
            db.session.commit()
            return jsonify({"message": "OrderDetail deleted successfully"}), 200
        except SQLAlchemyError as e:
            db.session.rollback()
            return jsonify({"message": "An error occurred while deleting", "error": str(e)}), 500


# crear una factura sin una orden asociada
@api.route('/manual-invoice', methods=['POST'])
@jwt_required()
def create_manual_invoice():
    try:
        # Verificar que el usuario sea administrador
        current_user = get_jwt_identity()
        if not current_user.get("is_admin"):
            return jsonify({"message": "Unauthorized"}), 403

        # Recibir los datos del formulario
        data = request.get_json()
        client_name = data.get("client_name")
        client_address = data.get("client_address")
        client_cif = data.get("client_cif")
        order_details = data.get("order_details", [])

        # Validar los datos requeridos
        if not client_name or not client_address or not order_details:
            return jsonify({"message": "Missing required fields"}), 400

        # Calcular el monto total de los productos
        amount = sum(
            detail.get("quantity", 1) * detail.get("price", 0.0)
            for detail in order_details
        )

        # Generar número de factura único
        invoice_number = Invoices.generate_next_invoice_number()

        # Crear el archivo PDF
        pdf_filename = f"invoice_{invoice_number}.pdf"
        file_path = os.path.join(current_app.config['INVOICE_FOLDER'], pdf_filename)
        pdf_path = f"/api/download-invoice/{pdf_filename}"
        os.makedirs(current_app.config['INVOICE_FOLDER'], exist_ok=True)

        pdf_buffer = BytesIO()
        pdf = canvas.Canvas(pdf_buffer, pagesize=A4)

        # Encabezado: Logo e información del proveedor
        image_url = "https://res.cloudinary.com/dewanllxn/image/upload/v1740167674/logo_uxlqof.png"
        pdf.drawImage(image_url, 300, 750, width=250, height=64)
        pdf.setTitle(f"Factura_{invoice_number}")
        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(50, 800, f"Factura No: {invoice_number}")
        pdf.setFont("Helvetica", 10)
        fecha_emision = datetime.now().strftime("%d/%m/%Y")
        pdf.drawString(50, 780, f"Fecha: {fecha_emision}")

        # Información del proveedor
        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(400, 700, "PROVEEDOR")
        pdf.setFont("Helvetica", 10)
        pdf.drawString(400, 680, "Sergio Arias Fernández")
        pdf.drawString(400, 665, "DNI 05703874N")
        pdf.drawString(400, 650, "Francisco Fernández Ordoñez 32")
        pdf.drawString(400, 635, "13170 Miguelturra")

        # Información del cliente
        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(50, 700, "Cliente")
        pdf.setFont("Helvetica", 10)
        pdf.drawString(50, 680, client_name)
        pdf.drawString(50, 665, client_address)
        pdf.drawString(50, 650, f"CIF: {client_cif}")
        pdf.drawString(50, 635, f"{data.get('phone', 'No proporcionado')}")

        # Detalles del pedido (Tabla)
        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(50, 580, "Detalles del Pedido")
        pdf.setFont("Helvetica", 10)
        data_table = [["Producto", "Cantidad", "Precio Unitario", "Total"]]
        for detail in order_details:
            row = [
                detail.get("product", "Producto desconocido"),
                detail.get("quantity", 1),
                f"{detail.get('price', 0.0):.2f} €",
                f"{detail.get('quantity', 1) * detail.get('price', 0.0):.2f} €"
            ]
            data_table.append(row)

        # Crear la tabla
        table = Table(data_table, colWidths=[6*cm, 3*cm, 3*cm, 3*cm])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.Color(1, 0.196, 0.302)),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
        ]))

        # Renderizar la tabla y calcular su altura
        y_position = 540  # Posición inicial de la tabla
        table.wrapOn(pdf, 50, y_position)
        table_height = table._height
        table.drawOn(pdf, 50, y_position - table_height)

        # Totales debajo de la tabla
        totals_y_position = y_position - table_height - 30
        if totals_y_position < 50:  # Mover a nueva página si no hay espacio
            pdf.showPage()
            totals_y_position = 750

        iva = amount - (amount / 1.21)
        base_imponible = amount - iva

        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(50, totals_y_position, f"Base Imponible: {base_imponible:.2f} €")
        pdf.drawString(50, totals_y_position - 20, f"IVA (21%): {iva:.2f} €")
        pdf.drawString(50, totals_y_position - 40, f"Total: {amount:.2f} €")

        # Guardar el archivo PDF
        pdf.save()
        pdf_buffer.seek(0)
        with open(file_path, "wb") as f:
            f.write(pdf_buffer.getvalue())

        # Registrar la factura en la base de datos
        new_invoice = Invoices(
            invoice_number=invoice_number,
            pdf_path=pdf_path,
            client_name=client_name,
            client_address=client_address,
            client_cif=client_cif,
            client_phone=data.get("phone"),
            amount=amount,
            order_details=order_details
        )
        db.session.add(new_invoice)
        db.session.commit()

        return jsonify({"data": new_invoice.serialize()}), 201

    except Exception as e:
        current_app.logger.error(f"Error al crear la factura manual: {str(e)}")
        return jsonify({"message": "An error occurred while creating the manual invoice.", "error": str(e)}), 500


@api.route('/admin/invoices/<int:invoice_id>/generate-pdf', methods=['POST'])
@jwt_required()
def admin_generate_invoice_pdf_v2(invoice_id):
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    request_data = request.get_json(silent=True) or {}
    if not isinstance(request_data, dict):
        return jsonify({
            "message": "El cuerpo de la peticion debe ser un objeto JSON.",
            "code": "INVALID_REQUEST_BODY",
        }), 400

    unexpected_fields = set(request_data) - {"regenerate"}
    if unexpected_fields:
        return jsonify({
            "message": "Solo se permite indicar si se desea regenerar el PDF.",
            "code": "INVOICE_PDF_BODY_NOT_ALLOWED",
        }), 400

    regenerate = request_data.get("regenerate", False)
    if not isinstance(regenerate, bool):
        return jsonify({
            "message": "El campo regenerate debe ser booleano.",
            "code": "INVALID_REGENERATE_VALUE",
        }), 400

    invoice = Invoices.query.get(invoice_id)
    if not invoice:
        return jsonify({
            "message": "Invoice not found",
            "code": "INVOICE_NOT_FOUND",
        }), 404

    try:
        invoice_folder = current_app.config["INVOICE_FOLDER"]
        previous_pdf_path = invoice.pdf_path
        previous_file_existed = _invoice_pdf_file_exists(invoice_folder, previous_pdf_path)

        result = generate_invoice_pdf(
            invoice,
            output_dir=invoice_folder,
            regenerate=regenerate,
        )
        reused_existing = (
            not regenerate
            and previous_file_existed
            and previous_pdf_path == result.pdf_path
        )
        db.session.commit()

        return jsonify(_serialize_admin_generated_invoice_pdf(
            invoice,
            result,
            generated=not reused_existing,
            regenerated=bool(regenerate),
        )), 200
    except InvoicePdfSnapshotMissing as exc:
        db.session.rollback()
        logger.warning(
            "Invoice PDF v2 cannot be generated for invoice_id=%s: snapshot or number missing",
            invoice_id,
        )
        message = "La factura emitida no tiene los datos necesarios para generar el PDF."
        code = "INVOICE_PDF_SNAPSHOT_MISSING"
        status_code = 422
        if "numero fiscal" in str(exc):
            message = "La factura no tiene numero fiscal emitido."
            code = "INVOICE_PDF_NOT_ISSUED"
            status_code = 409
        return jsonify({"message": message, "code": code}), status_code
    except InvoicePdfUnsupportedSchema:
        db.session.rollback()
        logger.warning("Invoice PDF v2 unsupported schema for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "La version del snapshot de factura no es compatible con este PDF.",
            "code": "INVOICE_PDF_SCHEMA_UNSUPPORTED",
        }), 422
    except InvoicePdfIntegrityError:
        db.session.rollback()
        logger.warning("Invoice PDF v2 hash mismatch for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "No se puede generar el PDF porque la integridad fiscal no coincide.",
            "code": "INVOICE_PDF_INTEGRITY_ERROR",
        }), 409
    except InvoicePdfWriteError as exc:
        db.session.rollback()
        logger.exception("Invoice PDF v2 write failed for invoice_id=%s", invoice_id)
        if "sobrescribir" in str(exc):
            return jsonify({
                "message": "Ya existe un PDF para esta factura y no se puede sobrescribir sin regeneracion explicita.",
                "code": "INVOICE_PDF_FILE_CONFLICT",
            }), 409
        return jsonify({
            "message": "No se ha podido escribir el PDF de la factura.",
            "code": "INVOICE_PDF_WRITE_FAILED",
        }), 500
    except Exception:
        db.session.rollback()
        logger.exception("Unexpected error generating Invoice PDF v2 for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "No se ha podido generar el PDF de la factura.",
            "code": "INVOICE_PDF_GENERATION_FAILED",
        }), 500


@api.route('/admin/invoices/<int:invoice_id>/send-email', methods=['POST'])
@jwt_required()
def admin_send_invoice_email_v2(invoice_id):
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    request_data = request.get_json(silent=True) or {}
    if not isinstance(request_data, dict):
        return jsonify({
            "message": "El cuerpo de la peticion debe ser un objeto JSON.",
            "code": "INVALID_REQUEST_BODY",
        }), 400
    if request_data:
        return jsonify({
            "message": "No se aceptan datos de email en esta ruta.",
            "code": "INVOICE_EMAIL_BODY_NOT_ALLOWED",
        }), 400

    invoice = Invoices.query.get(invoice_id)
    if not invoice:
        return jsonify({
            "message": "Invoice not found",
            "code": "INVOICE_NOT_FOUND",
        }), 404

    if not invoice.invoice_number or not invoice.issued_at:
        return jsonify({
            "message": "La factura debe estar emitida antes de enviarse por email.",
            "code": "INVOICE_EMAIL_NOT_ISSUED",
        }), 409

    if not invoice.pdf_path:
        return jsonify({
            "message": "La factura debe tener PDF generado antes de enviarse por email.",
            "code": "INVOICE_EMAIL_PDF_MISSING",
        }), 409

    attempts_before = int(invoice.email_attempts or 0)

    try:
        invoice_folder = current_app.config["INVOICE_FOLDER"]
        adapter = FlaskMailInvoiceAdapter(mail)
        result = send_invoice_email_v2(invoice, mailer=adapter, invoice_folder=invoice_folder)
        db.session.commit()

        return jsonify(_serialize_admin_invoice_email(invoice, result)), 200
    except InvoiceEmailSnapshotMissing:
        db.session.rollback()
        logger.warning("Invoice email v2 snapshot missing for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "La factura no contiene los datos necesarios para enviar el email.",
            "code": "INVOICE_EMAIL_SNAPSHOT_MISSING",
        }), 422
    except InvoiceEmailUnsupportedSchema:
        db.session.rollback()
        logger.warning("Invoice email v2 unsupported schema for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "La version del snapshot de factura no es compatible con el envio por email.",
            "code": "INVOICE_EMAIL_SCHEMA_UNSUPPORTED",
        }), 422
    except InvoiceEmailIntegrityError:
        db.session.rollback()
        logger.warning("Invoice email v2 hash mismatch for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "No se puede enviar el email porque la integridad fiscal no coincide.",
            "code": "INVOICE_EMAIL_INTEGRITY_ERROR",
        }), 409
    except InvoiceEmailRecipientMissing:
        db.session.rollback()
        logger.warning("Invoice email v2 missing recipient for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "La factura no contiene email de cliente.",
            "code": "INVOICE_EMAIL_RECIPIENT_MISSING",
        }), 422
    except InvoiceEmailPdfMissing:
        db.session.rollback()
        logger.warning("Invoice email v2 missing PDF for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "El PDF de la factura no esta disponible para enviarse por email.",
            "code": "INVOICE_EMAIL_PDF_MISSING",
        }), 409
    except (InvoiceEmailSendError, FlaskMailInvoiceAdapterError) as exc:
        db.session.rollback()
        logger.exception(
            "Invoice email v2 delivery failed phase=invoice_email invoice_id=%s error_type=%s message=%s",
            invoice_id,
            exc.__class__.__name__,
            "El adaptador de email no ha confirmado el envio.",
            exc_info=False,
        )
        try:
            _persist_invoice_email_failure(invoice_id, attempts_before)
        except Exception:
            db.session.rollback()
            logger.exception("Could not persist invoice email failure for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "No se ha podido enviar el email de la factura.",
            "code": "INVOICE_EMAIL_SEND_FAILED",
        }), 502
    except Exception:
        db.session.rollback()
        logger.exception("Unexpected invoice email v2 error for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "No se ha podido enviar el email de la factura.",
            "code": "INVOICE_EMAIL_FAILED",
        }), 500


@api.route('/admin/invoices/<int:invoice_id>/record-accounting', methods=['POST'])
@jwt_required()
def admin_record_invoice_accounting(invoice_id):
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    request_data = request.get_json(silent=True) or {}
    if not isinstance(request_data, dict):
        return jsonify({
            "message": "El cuerpo de la peticion debe ser un objeto JSON.",
            "code": "INVALID_REQUEST_BODY",
        }), 400
    if request_data:
        return jsonify({
            "message": "No se aceptan datos contables en esta ruta.",
            "code": "ACCOUNTING_BODY_NOT_ALLOWED",
        }), 400

    invoice = Invoices.query.get(invoice_id)
    if not invoice:
        return jsonify({
            "message": "Invoice not found",
            "code": "INVOICE_NOT_FOUND",
        }), 404

    if not invoice.invoice_number or not invoice.issued_at:
        return jsonify({
            "message": "La factura debe estar emitida antes de registrar el asiento contable.",
            "code": "INVOICE_NOT_ISSUED",
        }), 409

    try:
        existing_entry = AccountingEntry.query.filter_by(
            invoice_id=invoice.id,
            entry_type=ENTRY_TYPE_SALE,
        ).first()
        entry = create_accounting_entry(invoice, db_session=db.session)
        db.session.commit()

        return jsonify(_serialize_admin_accounting_entry(
            entry,
            already_existed=existing_entry is not None,
        )), 200
    except AccountingEntryValidationError:
        db.session.rollback()
        logger.exception("Invalid accounting entry snapshot for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "La factura no contiene los datos necesarios para registrar el asiento contable.",
            "code": "ACCOUNTING_ENTRY_SNAPSHOT_INVALID",
        }), 422
    except AccountingEntryUnsupportedSchema:
        db.session.rollback()
        logger.warning("Unsupported accounting snapshot schema for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "La version del snapshot de factura no es compatible con contabilidad.",
            "code": "ACCOUNTING_ENTRY_SCHEMA_UNSUPPORTED",
        }), 422
    except AccountingEntryIntegrityError:
        db.session.rollback()
        logger.warning("Accounting entry hash mismatch for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "No se puede registrar el asiento porque la integridad fiscal no coincide.",
            "code": "ACCOUNTING_ENTRY_INTEGRITY_ERROR",
        }), 409
    except IntegrityError:
        db.session.rollback()
        logger.exception("Accounting entry integrity conflict for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "Ya existe un registro contable para esta factura.",
            "code": "ACCOUNTING_ENTRY_CONFLICT",
        }), 409
    except Exception:
        db.session.rollback()
        logger.exception("Unexpected error recording accounting entry for invoice_id=%s", invoice_id)
        return jsonify({
            "message": "No se ha podido registrar el asiento contable.",
            "code": "ACCOUNTING_ENTRY_FAILED",
        }), 500


@api.route('/admin/accounting/sales/export', methods=['GET'])
@jwt_required()
def admin_export_sales_accounting_entries():
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    unexpected_params = set(request.args.keys()) - ALLOWED_ACCOUNTING_EXPORT_QUERY_PARAMS
    if unexpected_params:
        return jsonify({
            "message": "Solo se aceptan los filtros date_from y date_to.",
            "code": "ACCOUNTING_EXPORT_QUERY_NOT_ALLOWED",
        }), 400

    try:
        date_from = _parse_accounting_export_date(request.args.get("date_from"), "date_from")
        date_to = _parse_accounting_export_date(request.args.get("date_to"), "date_to")
    except ValueError:
        return jsonify({
            "message": "Las fechas deben tener formato YYYY-MM-DD.",
            "code": "ACCOUNTING_EXPORT_INVALID_DATE",
        }), 400

    if date_from and date_to and date_from > date_to:
        return jsonify({
            "message": "date_from no puede ser posterior a date_to.",
            "code": "ACCOUNTING_EXPORT_INVALID_RANGE",
        }), 400

    query = AccountingEntry.query.filter_by(entry_type=ENTRY_TYPE_SALE)
    if date_from:
        query = query.filter(AccountingEntry.invoice_date >= date_from)
    if date_to:
        query = query.filter(AccountingEntry.invoice_date <= date_to)

    entries = query.order_by(
        AccountingEntry.invoice_date.asc(),
        AccountingEntry.invoice_number.asc(),
        AccountingEntry.id.asc(),
    ).all()

    if not entries:
        return jsonify({
            "message": "No hay registros contables de ingresos para exportar.",
            "code": "ACCOUNTING_EXPORT_NO_RECORDS",
        }), 404

    filename = _accounting_sales_export_filename(date_from, date_to)
    output_path = os.path.join(_accounting_export_folder(), filename)

    try:
        result = export_sales_accounting_entries(entries, output_path=output_path, overwrite=True)
        return send_file(
            result.output_path,
            as_attachment=True,
            download_name=result.filename,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except AccountingExcelExportError:
        logger.exception("Accounting sales export failed")
        return jsonify({
            "message": "No se ha podido generar la exportacion de ingresos.",
            "code": "ACCOUNTING_EXPORT_FAILED",
        }), 500
    except Exception:
        logger.exception("Unexpected accounting sales export error")
        return jsonify({
            "message": "No se ha podido generar la exportacion de ingresos.",
            "code": "ACCOUNTING_EXPORT_FAILED",
        }), 500


# Descarga un archivo PDF de factura generado previamente
@api.route('/download-invoice/<filename>', methods=['GET'])
@jwt_required()
def download_invoice(filename):
    current_user = get_jwt_identity()
    try:
        safe_filename = os.path.basename(filename)
        if safe_filename != filename:
            return jsonify({"message": "Invoice not found"}), 404

        invoice = Invoices.query.filter_by(
            pdf_path=f"/api/download-invoice/{safe_filename}"
        ).first()
        if not invoice:
            return jsonify({"message": "Invoice not found"}), 404

        if not current_user.get("is_admin"):
            if not invoice.order or invoice.order.user_id != current_user['user_id']:
                return jsonify({"message": "Invoice not found"}), 404

        try:
            resolved_pdf = resolve_invoice_pdf_download(
                invoice,
                current_app.config['INVOICE_FOLDER'],
            )
        except InvoicePdfDownloadFileMissing:
            current_app.logger.warning(
                "No se encontró el PDF físico para la factura %s en %s.",
                invoice.invoice_number,
                safe_filename
            )
            if current_user.get("is_admin"):
                current_app.logger.info(
                    "Regenerando en memoria la factura %s solo para descarga admin.",
                    invoice.invoice_number
                )
                regenerated_pdf = render_original_order_invoice_pdf(
                    **_build_original_invoice_render_kwargs(invoice)
                )
                return send_file(
                    BytesIO(regenerated_pdf),
                    as_attachment=True,
                    download_name=f"factura_{invoice.invoice_number}.pdf",
                    mimetype='application/pdf'
                )
            return jsonify({"message": "No se encontró el archivo PDF para esta factura."}), 404
        except InvoicePdfDownloadInvalidPath:
            return jsonify({"message": "Invoice not found"}), 404

        return send_file(
            resolved_pdf.file_path,
            as_attachment=True,
            download_name=safe_filename,
            mimetype='application/pdf'
        )
    except Exception:
        current_app.logger.exception("Error inesperado al descargar la factura.")
        return jsonify({"message": "An error occurred while downloading the invoice."}), 500

# Recupera todas las facturas con paginación
@api.route('/invoices/<int:invoice_id>/regenerate-pdf', methods=['POST'])
@jwt_required()
def regenerate_invoice_pdf(invoice_id):
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    try:
        invoice = Invoices.query.get(invoice_id)
        if not invoice:
            return jsonify({"message": "Invoice not found"}), 404

        if not invoice.order_id:
            return jsonify({
                "message": "Esta acción solo está disponible para facturas asociadas a pedidos."
            }), 400

        regeneration_result = _regenerate_invoice_pdf_to_storage(invoice)

        current_app.logger.info(
            "Factura %s regenerada manualmente por admin %s en %s",
            invoice.invoice_number,
            current_user.get("email"),
            regeneration_result["file_path"]
        )

        return jsonify({
            "message": "Factura regenerada correctamente.",
            "data": invoice.serialize_admin(),
        }), 200
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(
            "Error al regenerar manualmente la factura %s: %s",
            invoice_id,
            str(e)
        )
        return jsonify({
            "message": "No se pudo regenerar la factura.",
            "error": str(e)
        }), 500


def _serialize_invoice_for_user(invoice, current_user):
    if current_user.get("is_admin"):
        return invoice.serialize_admin()
    return invoice.serialize_summary()


@api.route('/invoices', methods=['GET'])
@jwt_required()
def get_invoices():
    current_user = get_jwt_identity()
    try:
        # Parámetros de paginación
        start = int(request.args.get('_start', 0))
        end = int(request.args.get('_end', 10))
        sort = request.args.get('_sort', 'id')
        order = request.args.get('_order', 'DESC').upper()

        # Obtener el número total de facturas
        if current_user.get("is_admin"):
            query = Invoices.query
        else:
            query = Invoices.query.join(Orders, Invoices.order_id == Orders.id).filter(
                Orders.user_id == current_user['user_id']
            )

        sort_col = getattr(Invoices, sort, Invoices.id)
        if order not in ('ASC', 'DESC'):
            order = 'DESC'

        query = query.order_by(
            sort_col.desc() if order == 'DESC' else sort_col.asc()
        )

        total_count = query.count()

        # Obtener las facturas dentro del rango solicitado
        invoices = query.slice(start, end).all()

        # Crear la respuesta con los encabezados necesarios
        response = jsonify([
            _serialize_invoice_for_user(invoice, current_user) for invoice in invoices
        ])
        response.headers['X-Total-Count'] = total_count
        response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'

        return response, 200
    except Exception as e:
        return jsonify({"message": "Error retrieving invoices", "error": str(e)}), 500

# Recupera una factura específica por su ID
@api.route('/invoices/<int:invoice_id>', methods=['GET'])
@jwt_required()
def get_invoice_by_id(invoice_id):
    current_user = get_jwt_identity()
    try:
        # Obtener la factura por ID
        if current_user.get("is_admin"):
            invoice = Invoices.query.get(invoice_id)
        else:
            invoice = Invoices.query.join(Orders, Invoices.order_id == Orders.id).filter(
                Invoices.id == invoice_id,
                Orders.user_id == current_user['user_id']
            ).first()
        if not invoice:
            return jsonify({"message": "Invoice not found"}), 404

        # Crear la respuesta
        response = jsonify(_serialize_invoice_for_user(invoice, current_user))
        response.headers['Access-Control-Expose-Headers'] = 'X-Total-Count'

        return response, 200
    except Exception as e:
        return jsonify({"message": "Error retrieving invoice", "error": str(e)}), 500


@api.route('/favorites', methods=['OPTIONS', 'GET', 'POST'])
@jwt_required(optional=True)  
def handle_favorites():
    if request.method == "OPTIONS":
        # Manejar el preflight de CORS
        response = jsonify({"message": "Preflight request successful"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        response.headers.add("Access-Control-Allow-Headers", "Content-Type, Authorization")
        response.headers.add("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        return response, 200
    current_user = get_jwt_identity()
    if request.method == 'GET':
        # Obtener todos los favoritos del usuario actual
        if not current_user:
            return jsonify({"message": "Debe estar autenticado para acceder a los favoritos"}), 401
        favorites = db.session.execute(db.select(Favorites).where(Favorites.usuario_id == current_user['user_id'])).scalars()
        products = [Products.query.get(fav.producto_id).serialize() for fav in favorites]
        response = jsonify(products)
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 200
    if request.method == 'POST':
        if not current_user:
            return jsonify({"message": "Debe estar autenticado para añadir a favoritos"}), 401
        data = request.get_json()
        product_id = data.get('product_id')
        # Verificar si el producto ya está en favoritos
        existing_favorite = db.session.execute(db.select(Favorites).where(Favorites.usuario_id == current_user['user_id'], Favorites.producto_id == product_id)).scalar()
        if existing_favorite:
            return jsonify({"message": "Producto ya está en favoritos"}), 409
        # Crear nuevo favorito
        new_favorite = Favorites(usuario_id=current_user['user_id'], producto_id=product_id)
        db.session.add(new_favorite)
        db.session.commit()
        response = jsonify({"message": "Producto añadido a favoritos"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response, 201


@api.route('/favorites/<int:product_id>', methods=['OPTIONS', 'DELETE'])
@jwt_required(optional=True)
def remove_favorite(product_id):
    if request.method == "OPTIONS":
        # Manejar el preflight de CORS
        response = jsonify({"message": "Preflight request successful"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        response.headers.add("Access-Control-Allow-Headers", "Content-Type, Authorization")
        response.headers.add("Access-Control-Allow-Methods", "DELETE, OPTIONS")
        return response, 200
    current_user = get_jwt_identity()
    if not current_user:
        return jsonify({"message": "Debe estar autenticado para eliminar de favoritos"}), 401
    favorite = db.session.execute(db.select(Favorites).where(Favorites.usuario_id == current_user['user_id'], Favorites.producto_id == product_id)).scalar()
    if not favorite:
        return jsonify({"message": "Producto no encontrado en favoritos"}), 404
    db.session.delete(favorite)
    db.session.commit()
    response = jsonify({"message": "Producto eliminado de favoritos"})
    response.headers['Access-Control-Allow-Origin'] = '*'
    return response, 200


@api.route('/cart', methods=['OPTIONS', 'GET', 'POST'])
@jwt_required()
def handle_cart():
    if request.method == "OPTIONS":
        # Manejar el preflight de CORS
        response = jsonify({"message": "Preflight request successful"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        response.headers.add("Access-Control-Allow-Headers", "Content-Type, Authorization")
        response.headers.add("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        return response, 200
    current_user = get_jwt_identity()
    if request.method == 'GET':
        # Obtener los productos en el carrito del usuario actual
        try:
            cart_items = (Cart.query.filter_by(usuario_id=current_user['user_id'])
                          .options(joinedload(Cart.product).joinedload(Products.categoria)).all())
            products = cart_price_projection(cart_items)

            response = jsonify(products)
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 200
        except Exception:
            logger.exception("Error retrieving cart for user %s", current_user.get('user_id'))
            response = jsonify({"message": "Internal server error"})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 500
    if request.method == 'POST':
        data = request.get_json() or {}
        product_id = data.get('product_id')

        if not product_id:
            return jsonify({"message": "Product ID is required"}), 400

        try:
            quantity = int(data.get('quantity', 1))
        except (TypeError, ValueError):
            return jsonify({"message": "La cantidad debe ser al menos 1"}), 400

        if quantity < 1:
            return jsonify({"message": "La cantidad debe ser al menos 1"}), 400

        try:
            product = Products.query.get(product_id)
            if not product:
                return jsonify({"message": "Producto no encontrado"}), 404

            alto = data.get('alto')
            ancho = data.get('ancho')
            price_quote = build_product_configuration_quote(
                product=product,
                alto=alto,
                ancho=ancho,
                anclaje=data.get('anclaje'),
                color=data.get('color'),
                screw_option=data.get('screw_option'),
                quantity=quantity,
            )
            recalculated_total = price_quote["unit_price"]

            new_cart_item = Cart(
                usuario_id=current_user['user_id'],
                producto_id=product_id,
                alto=alto,
                ancho=ancho,
                anclaje=price_quote["anclaje"],
                color=price_quote["color"],
                screw_option=price_quote["screw_option"],
                screw_length_mm=price_quote["screw_length_mm"],
                screw_supplement=price_quote["screw_supplement"],
                precio_total=recalculated_total,
                quantity=quantity,
                added_at=datetime.now(timezone.utc)
            )

            db.session.add(new_cart_item)
            db.session.commit()

            # 🔥 DEVOLVER CARRITO ACTUALIZADO
            updated_cart_items = Cart.query.filter_by(
                usuario_id=current_user['user_id']
            ).all()

            updated_cart = cart_price_projection(updated_cart_items)

            return jsonify(updated_cart), 201

        except ValueError as e:
            db.session.rollback()
            return jsonify({"message": str(e)}), 400
        except Exception:
            db.session.rollback()
            logger.exception("Error adding product %s to cart for user %s", product_id, current_user.get('user_id'))
            return jsonify({"message": "Internal server error"}), 500


@api.route('/cart/acknowledge-prices', methods=['POST'])
@jwt_required()
def acknowledge_cart_price_changes():
    current_user = get_jwt_identity()
    data = request.get_json(silent=True) or {}
    try:
        confirmed, items = acknowledge_cart_prices(
            db.session, Cart, current_user['user_id'], data.get('lines')
        )
    except ValueError as exc:
        db.session.rollback()
        return jsonify({'message': str(exc)}), 400
    except Exception:
        db.session.rollback()
        logger.exception('Error confirming cart prices for user %s', current_user['user_id'])
        return jsonify({'message': 'Internal server error'}), 500
    if not confirmed:
        db.session.rollback()
        return jsonify({'message': 'El carrito o las tarifas han cambiado. Revisa los precios actuales.', 'items': items}), 409
    return jsonify(items), 200


@api.route('/cart/<int:product_id>', methods=['PUT'])
@jwt_required()
def update_cart_item(product_id):
    current_user = get_jwt_identity()
    data = request.get_json() or {}

    try:
        cart_item = Cart.query.filter_by(
            usuario_id=current_user['user_id'],
            producto_id=product_id,
            alto=data.get('alto'),
            ancho=data.get('ancho'),
            anclaje=data.get('anclaje'),
            color=data.get('color'),
            screw_option=data.get('screw_option') or DEFAULT_CONFIGURATOR_SCREW_OPTION,
        ).first()

        if not cart_item:
            response = jsonify({"message": "Producto no encontrado en el carrito con esas especificaciones"})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 404

        try:
            quantity = int(data.get('quantity', cart_item.quantity))
        except (TypeError, ValueError):
            response = jsonify({"message": "La cantidad debe ser al menos 1"})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 400

        if quantity < 1:
            response = jsonify({"message": "La cantidad debe ser al menos 1"})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 400

        product = Products.query.get(product_id)
        if not product:
            response = jsonify({"message": "Producto no encontrado"})
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Expose-Headers'] = 'Authorization'
            return response, 404

        price_quote = build_product_configuration_quote(
            product=product,
            alto=cart_item.alto,
            ancho=cart_item.ancho,
            anclaje=cart_item.anclaje,
            color=cart_item.color,
            screw_option=cart_item.screw_option,
            quantity=quantity,
        )

        cart_item.quantity = quantity
        cart_item.precio_total = price_quote["unit_price"]
        cart_item.anclaje = price_quote["anclaje"]
        cart_item.color = price_quote["color"]
        cart_item.screw_option = price_quote["screw_option"]
        cart_item.screw_length_mm = price_quote["screw_length_mm"]
        cart_item.screw_supplement = price_quote["screw_supplement"]
        db.session.commit()

        updated_cart_items = Cart.query.filter_by(usuario_id=current_user['user_id']).all()
        updated_cart = cart_price_projection(updated_cart_items)

        response = jsonify(updated_cart)
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 200

    except ValueError as e:
        db.session.rollback()
        response = jsonify({"message": str(e)})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 400
    except Exception:
        db.session.rollback()
        logger.exception("Error updating cart item %s for user %s", product_id, current_user.get('user_id'))
        response = jsonify({"message": "Internal server error"})
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Expose-Headers'] = 'Authorization'
        return response, 500


@api.route('/cart/<int:product_id>', methods=['DELETE'])
@jwt_required()
def remove_from_cart(product_id):
    current_user = get_jwt_identity()
    try:
        data = request.get_json() or {}  # Obtener las especificaciones del producto
        cart_item = Cart.query.filter_by(
            usuario_id=current_user['user_id'],
            producto_id=product_id,
            alto=data.get('alto'),
            ancho=data.get('ancho'),
            anclaje=data.get('anclaje'),
            color=data.get('color'),
            screw_option=data.get('screw_option') or DEFAULT_CONFIGURATOR_SCREW_OPTION,
        ).first()
        if not cart_item:
            return jsonify({"message": "Producto no encontrado en el carrito con esas especificaciones"}), 404
        db.session.delete(cart_item)
        db.session.commit()
        # Obtener el carrito actualizado
        updated_cart_items = Cart.query.filter_by(usuario_id=current_user['user_id']).all()
        updated_cart = cart_price_projection(updated_cart_items)
        return jsonify({"message": "Producto eliminado del carrito", "updated_cart": updated_cart}), 200
    except Exception:
        db.session.rollback()
        logger.exception("Error removing cart item %s for user %s", product_id, current_user.get('user_id'))
        return jsonify({"message": "Internal server error"}), 500


@api.route('/cart/clear', methods=['POST'])
@jwt_required()
def clear_cart():
    current_user = get_jwt_identity()
    try:
        Cart.query.filter_by(usuario_id=current_user['user_id']).delete()
        db.session.commit()
        return jsonify({"message": "Carrito vaciado con éxito"}), 200
    except Exception:
        db.session.rollback()
        logger.exception("Error clearing cart for user %s", current_user.get('user_id'))
        return jsonify({"message": "Internal server error"}), 500


@api.route('/admin/cart-reminders/<int:user_id>/send', methods=['POST'])
@jwt_required()
def send_cart_reminder(user_id):
    current_user = get_jwt_identity()

    if not current_user.get("is_admin"):
        return jsonify({"message": "Access forbidden: Admins only"}), 403

    try:
        target_user = Users.query.get(user_id)
        if not target_user:
            return jsonify({"message": "Usuario no encontrado"}), 404

        if not target_user.email:
            return jsonify({"message": "El usuario no tiene email registrado"}), 400

        cart_items = (
            Cart.query
            .filter_by(usuario_id=user_id)
            .order_by(Cart.added_at.desc())
            .all()
        )

        if not cart_items:
            return jsonify({"message": "El usuario no tiene productos en el carrito"}), 400

        latest_cart_added_at = next((item.added_at for item in cart_items if item.added_at), None)
        if latest_cart_added_at:
            later_order = (
                Orders.query
                .filter(
                    Orders.user_id == user_id,
                    Orders.order_date > latest_cart_added_at
                )
                .order_by(Orders.order_date.desc())
                .first()
            )

            if later_order:
                return jsonify({
                    "message": "El usuario ya tiene un pedido posterior al último movimiento del carrito. No se ha enviado el recordatorio.",
                    "order_id": later_order.id,
                    "locator": later_order.locator,
                    "order_date": later_order.order_date.isoformat() if later_order.order_date else None
                }), 409

        frontend_base_url = (current_app.config.get("FRONTEND_URL") or "https://www.metalwolft.com").rstrip("/")
        cart_url = f"{frontend_base_url}/cart"
        email_payload = _build_cart_reminder_email_payload(target_user, cart_items, cart_url)

        email_sent = send_email(
            subject=email_payload["subject"],
            recipients=[target_user.email],
            body=email_payload["body"],
            html=email_payload["html"]
        )

        if not email_sent:
            current_app.logger.error(
                "No se pudo enviar el recordatorio manual de carrito al usuario %s (%s)",
                target_user.id,
                target_user.email
            )
            return jsonify({"message": "No se pudo enviar el recordatorio del carrito"}), 500

        current_app.logger.info(
            "Recordatorio manual de carrito enviado por admin %s al usuario %s (%s) con %s líneas",
            current_user.get("email"),
            target_user.id,
            target_user.email,
            len(cart_items)
        )

        return jsonify({
            "message": "Recordatorio de carrito enviado correctamente.",
            "data": {
                "user_id": target_user.id,
                "email": target_user.email,
                "line_count": len(cart_items),
                "latest_cart_added_at": latest_cart_added_at.isoformat() if latest_cart_added_at else None
            }
        }), 200
    except Exception as e:
        current_app.logger.error(
            "Error al enviar recordatorio manual de carrito al usuario %s: %s",
            user_id,
            str(e)
        )
        return jsonify({
            "message": "No se pudo enviar el recordatorio del carrito.",
            "error": str(e)
        }), 500


@api.route('/me', methods=["GET"])
@jwt_required()
def get_me():
    identity = get_jwt_identity()
    user_id = identity.get("user_id")

    user = Users.query.get(user_id)
    if not user:
        return jsonify({"message": "User not found"}), 404

    return jsonify(serialize_customer_profile(user)), 200


@api.route('/me', methods=["PUT", "PATCH"])
@jwt_required()
def update_me():
    identity = get_jwt_identity()
    user_id = identity.get("user_id")

    user = Users.query.get(user_id)
    if not user:
        return jsonify({"message": "User not found"}), 404

    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({
            "message": "Los datos del perfil deben ser un objeto.",
            "field": "profile",
        }), 400

    if "password" in data:
        return jsonify({
            "message": "Cambia la contraseña mediante el proceso seguro de cuenta.",
            "field": "password",
        }), 400

    try:
        profile_update = normalize_customer_profile_update(data)
    except CustomerSnapshotValidationError as error:
        return _customer_snapshot_validation_response(error)

    for field, value in profile_update.items():
        setattr(user, field, value)

    try:
        db.session.commit()
        return jsonify(serialize_customer_profile(user)), 200
    except Exception:
        db.session.rollback()
        logger.exception("Error updating profile for user %s", user_id)
        return jsonify({"message": "Error interno"}), 500


@api.route('/auth/change-password', methods=['POST'])
@jwt_required()
def change_password():
    identity = get_jwt_identity()
    user = db.session.get(Users, identity.get("user_id")) if identity else None
    if user is None or user.is_active is False:
        return jsonify({"message": "Sesión no válida."}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"message": "Solicitud inválida."}), 400
    current_password = data.get("current_password")
    new_password = data.get("new_password")
    if not isinstance(current_password, str) or not isinstance(new_password, str):
        return jsonify({"message": "Indica tu contraseña actual y una contraseña nueva válida."}), 400
    if not user.password:
        return jsonify({"message": "Esta cuenta no tiene contraseña local. Utiliza la recuperación por correo."}), 403
    try:
        current_length = len(current_password.encode("utf-8"))
    except UnicodeEncodeError:
        return jsonify({"message": "Contraseña actual incorrecta."}), 403
    if current_length > 1024:
        return jsonify({"message": "Contraseña actual incorrecta."}), 403

    try:
        allowed = reserve_password_attempt(user.id)
    except CredentialRateLimitUnavailable:
        return jsonify({"message": "Servicio temporalmente no disponible."}), 503
    if not allowed:
        return jsonify({"message": "Demasiados intentos. Inténtalo más tarde."}), 429

    if not bcrypt.checkpw(
        current_password.encode("utf-8"), user.password.encode("utf-8")
    ):
        return jsonify({"message": "Contraseña actual incorrecta."}), 403

    try:
        release_successful_attempt(user.id)
    except CredentialRateLimitUnavailable:
        return jsonify({"message": "Servicio temporalmente no disponible."}), 503
    if not valid_new_password(new_password) or new_password == current_password:
        return jsonify({"message": "La contraseña nueva debe ser distinta y tener entre 8 y 72 bytes UTF-8."}), 400

    try:
        changed = replace_password_if_version(user, new_password, user.credential_version)
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"message": "No se pudo cambiar la contraseña."}), 503
    if not changed:
        return jsonify({"message": "La contraseña cambió durante la solicitud. Inicia sesión de nuevo."}), 409
    response = jsonify({"message": "Contraseña actualizada. Inicia sesión de nuevo."})
    response.headers["Cache-Control"] = "no-store"
    return response, 200
