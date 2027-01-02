import hmac
import math
import os
import re
import secrets
import calendar
import gettext
from datetime import date
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import urlsplit

from flask import abort, request, Response, current_app, send_file, flash, redirect, session, url_for, render_template, jsonify, has_request_context, g
from flask_admin import Admin, AdminIndexView, BaseView, expose
from flask_admin import translations as admin_translations
from flask_admin.actions import action
from markupsafe import Markup, escape
from flask_admin.contrib.sqla import ModelView
from flask_admin.contrib.sqla.form import InlineModelConverter, InlineModelFormList
from flask_admin.form import RenderTemplateWidget, SecureForm
from api.admin_csrf import issue_admin_csrf_token, valid_admin_csrf_token
from flask_admin.model.template import EndpointLinkRowAction
from wtforms import Form, validators
from wtforms.i18n import get_translations as get_wtforms_translations
from wtforms.fields import (
    BooleanField,
    DateField,
    DateTimeField,
    DecimalField,
    IntegerField,
    SelectField,
    StringField,
    TextAreaField,
)
from .models import (
    db, Users, Products, ProductImages, OrderDeliveryDateChange,
    Categories, Subcategories, Cart,
    Orders, OrderDetails, Favorites,
    Posts, Comments, Invoices, VeriFactuRecord, DeliveryEstimateConfig,
    DeliveryHolidayCalendar, DeliveryNationalHoliday,
    GoogleAdsMonthlySpend, GoogleAdsMonthlySpendChange, GoogleAdsImportedMonthlyCost, GoogleAdsPurchaseMonthly, DesignServiceConfig, DesignServicePriceTier, DesignRequest,
    AccountingEntry, SupplierInvoice, SupplierInvoiceDocument, SupplierInvoiceExtraction,
    SupplierInvoiceTaxBreakdown,
    ManualInvoiceDraft, ManualInvoiceDraftLine, ManualOrderDraft, ManualOrderDraftLine,
    WorkOrder, CheckoutSessions, PaintConsumptionConfig, PaintReference, PaintColorLink, PaintMovement, PaintValuationEntry,
    PaintWorkSession, PaintWorkSessionLine, PaintWorkSessionMovement, PaintAutoConsumptionIssue,
    ConfirmedOrderContext, CustomerPhotoRequest, CustomerPhotoFollowupNote,
)
from api.paint_inventory import paint_stock_liters, paint_stocks_liters, record_paint_movement, record_paint_purchase, record_paint_count
from api.paint_valuation import (
    accredit_estimate, container_valuation_cost, purchase_prices, record_stock_valuation, record_value_correction, reference_price_summaries,
    valuation_balance, valuation_balances,
)
from api.paint_forecast import DEFAULT_LITERS_PER_UNIT, forecast_paint, paint_category
from api.paint_work_sessions import (
    _reference_matches, paint_progress_for_details, pending_paint_work_lines,
    record_paint_work_session,
)
from api.paint_auto_consumption import pending_consumption_groups, process_paint_consumption
from api.accounting_excel_service import (
    AccountingExcelExportError,
    export_sales_accounting_entries,
)
from api.commercial_orders_export_service import build_workbook, iter_orders
from api.delivery_estimate_service import (
    DeliveryCalendarUnavailable, active_delivery_config,
    confirmed_holidays, estimate_with_calendar, madrid_today,
)
from api.delivery_estimate_cache import revalidate_delivery_estimate_cache, revalidate_product_prices_cache
from api.product_image_order_service import (
    ProductImageOrderError, image_order_entries, save_product_image_order,
)
from api.product_price_service import ProductPriceConflict, ProductPriceError, save_regular_prices
from api.product_discount import calculate_discount_percentage
from api.commercial_analytics_service import (
    annual_comparison, commercial_indicators, configuration_distributions, product_evolution,
    ranked_physical_models,
    resolve_commercial_period, resolve_ranking_period,
)
from api.google_ads_csv_service import MAX_BYTES, ads_dashboard_data, import_monthly_costs, parse_monthly_cost_csv
from api.google_ads_manual_service import effective_monthly_costs, save_manual_cost, unconfirmed_manual_costs
from api.google_ads_purchase_service import (
    MAX_BYTES as PURCHASE_MAX_BYTES, import_purchase_months, parse_purchase_csv,
    purchase_dashboard_data, save_manual_purchase,
)
from api.aeat_sales_ledger_service import (
    AeatSalesLedgerError,
    export_aeat_sales_ledger,
)
from api.aeat_unified_ledger_service import (
    AeatUnifiedLedgerError,
    export_aeat_unified_ledger,
)
from api.flask_mail_invoice_adapter import FlaskMailInvoiceAdapter, FlaskMailInvoiceAdapterError
from api.email_routes import OrderUpdateEmailChange, send_order_update_email
from api.private_object_storage import get_private_object_storage
from api.invoice_accounting_service import (
    AccountingEntryIntegrityError,
    AccountingEntryUnsupportedSchema,
    AccountingEntryValidationError,
    create_accounting_entry,
)
from api.supplier_invoice_registration_service import (
    SupplierInvoiceDuplicateError,
    SupplierInvoiceRegistrationError,
    SupplierInvoiceRegistrationValidationError,
    apply_supplier_invoice_expense_classification_defaults,
    find_possible_supplier_invoice_duplicates,
    propose_aeat_expense_concept_code,
    propose_expense_deductible_amount,
    register_supplier_invoice,
    requires_nonstandard_g01_confirmation,
)
from api.supplier_invoice_legacy_expense_aeat_service import (
    LegacySupplierInvoiceExpenseAeatError,
    classify_legacy_supplier_invoice_expense_aeat,
    is_legacy_supplier_invoice_eligible_for_manual_classification,
    legacy_supplier_invoice_expense_details,
)
from api.supplier_invoice_document_service import (
    SupplierInvoiceDocumentDeletionBlockedError,
    SupplierInvoiceDocumentDeletionError,
    SupplierInvoiceDocumentDeletionPersistenceError,
    SupplierInvoiceDocumentDeletionStorageError,
    SupplierInvoiceDocumentError,
    SupplierInvoiceDocumentImmutabilityError,
    SupplierInvoiceDocumentPersistenceError,
    SupplierInvoiceDocumentValidationError,
    can_delete_supplier_invoice_document,
    delete_supplier_invoice_document,
    upload_supplier_invoice_document,
)
from api.supplier_invoice_document_storage import (
    SupplierInvoiceDocumentStorageConfigurationError,
    SupplierInvoiceDocumentStorageOperationError,
    get_supplier_invoice_document_storage,
)
from api.supplier_invoice_extraction_service import (
    SupplierInvoiceExtractionApplyError,
    SupplierInvoiceExtractionEligibilityError,
    SupplierInvoiceExtractionError,
    apply_supplier_invoice_extraction,
    get_supplier_invoice_extraction_provider,
    run_supplier_invoice_extraction,
)
from api.invoice_pdf_download_service import (
    InvoicePdfDownloadFileMissing,
    InvoicePdfDownloadInvalidPath,
    InvoicePdfDownloadUnavailable,
    resolve_invoice_pdf_download,
)
from api.invoice_pdf_service import (
    InvoicePdfIntegrityError,
    InvoicePdfSnapshotMissing,
    InvoicePdfUnsupportedSchema,
    InvoicePdfWriteError,
    generate_invoice_pdf,
)
from api.invoice_email_service import (
    EMAIL_STATUS_FAILED,
    EMAIL_STATUS_SENT,
    InvoiceEmailIntegrityError,
    InvoiceEmailPdfMissing,
    InvoiceEmailRecipientMissing,
    InvoiceEmailSendError,
    InvoiceEmailSnapshotMissing,
    InvoiceEmailUnsupportedSchema,
    send_invoice_email as send_invoice_email_v2,
)
from api.utils import mail
from api.cart_reminder_service import (
    CartReminderDeliveryError,
    CartReminderIneligibleError,
    get_cart_reminder_eligibility,
    send_manual_cart_reminder,
)
from api.invoice_admin_helpers import (
    build_invoice_issuer_from_config,
    invoice_admin_actor_from_basic_auth,
    select_invoice_confirmation_context_for_invoice,
)
from api.invoice_issue_service import (
    CORRECTIVE_INVOICE_TYPE,
    ORDINARY_INVOICE_TYPE,
    InvoiceIssueError,
    InvoiceNumberError,
    issue_invoice_for_order,
    issue_total_rectification_for_invoice,
)
from api.manual_invoice_issue_service import issue_manual_invoice
from api.manual_order_draft_issue_service import (
    ManualOrderDraftIssueError,
    issue_manual_order_draft,
)
from api.order_confirmation_email_service import send_order_confirmation_email
from api.customer_photo_service import (
    CustomerPhotoError, create_photo_request, rotate_photo_link,
    review_photo_request, review_deadline_on, commercial_license_expires_at,
    has_active_commercial_license, madrid_today, utcnow,
    photo_promotion_opted_out, register_photo_promotion_opt_out,
)
from api.customer_photo_license import PHOTO_LICENSE_VERSION
from api.order_confirmation_context import get_order_confirmation_recipient_email
from api.manual_order_draft_service import (
    ManualOrderDraftError,
    invalidate_manual_order_draft_review,
    is_manual_order_draft_review_current,
    review_manual_order_draft,
)
from api.customer_snapshot import CustomerSnapshotValidationError, normalize_customer_snapshot
from api.design_service import (
    DesignServiceValidationError,
    assert_order_accepts_physical_detail,
    order_contains_design_service,
    transition_design_request_status,
)
from api.design_result_email_service import send_design_result_ready_email
from api.design_delivery_service import DesignDeliveryError, apply_delivery_changes, has_complete_delivery
from api.design_result_service import (
    DesignResultError,
    DesignResultPersistenceError,
    compensate_design_result_upload,
    result_metadata_state,
    upload_design_result,
)
from api.private_object_storage import (
    PrivateObjectStorageConfigurationError,
    PrivateObjectStorageOperationError,
)
from api.manual_invoice_snapshot_builder import build_manual_invoice_snapshot
from api.work_order_builder import (
    WorkOrderBuilder,
    WorkOrderValidationError,
    get_or_create_work_order,
)
from api.work_order_pdf_service import generate_work_order_pdf
from api.delivery_receipt_builder import build_delivery_receipt, DeliveryReceiptValidationError
from api.delivery_receipt_pdf_service import generate_delivery_receipt_pdf
from api.invoice_legacy_rectification_aeat_service import (
    LegacyRectificationAeatClassificationError,
    SUPPORTED_LEGACY_AEAT_TYPES,
    classify_legacy_total_rectification_aeat,
    is_legacy_rectification_eligible_for_manual_classification,
    legacy_rectification_details,
)
from api.invoice_snapshot_builder import (
    FINAL_CHECKOUT_STATUSES,
    SUPPORTED_TOTAL_RECTIFICATION_AEAT_TYPES,
    RECTIFICATION_REASON_TEXTS,
    InvoiceSnapshotValidationError,
)
from api.verifactu_record_service import (
    VeriFactuRecordConcurrencyError,
    VeriFactuRecordIntegrityError,
    VeriFactuRecordUnsupportedSchema,
    VeriFactuRecordValidationError,
    create_verifactu_registration_record,
    prepare_verifactu_record_for_submission,
    verifactu_system_identity_from_config,
)
from datetime import date, datetime, timezone, timedelta
from sqlalchemy import and_, func, inspect, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from api.order_confirmation_context import (
    get_order_customer_snapshot,
    get_order_quote_snapshot,
)
from api.utils import (
    CONFIGURATOR_ANCHORAGES,
    CONFIGURATOR_COLORS,
    CONFIGURATOR_SCREW_OPTIONS,
    SCREW_OPTION_NOT_APPLICABLE,
)


# Credenciales desde ENV
ADMIN_USER = os.getenv('ADMIN_USER')
ADMIN_PW   = os.getenv('ADMIN_PW')


def _admin_credentials_valid(auth):
    if not ADMIN_USER or not ADMIN_PW:
        return False
    username = auth.get('username')
    password = auth.get('password')
    return bool(
        isinstance(username, str) and isinstance(password, str)
        and hmac.compare_digest(username.encode('utf-8'), ADMIN_USER.encode('utf-8'))
        and hmac.compare_digest(password.encode('utf-8'), ADMIN_PW.encode('utf-8'))
    )


def _dashboard_month_windows(now):
    """Compare UTC month-to-date with the same clock time in the prior month."""
    import calendar
    from datetime import timedelta

    current_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    previous_last_day = current_start - timedelta(days=1)
    previous_start = previous_last_day.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    comparable_day = min(now.day, calendar.monthrange(previous_start.year, previous_start.month)[1])
    previous_end = now.replace(year=previous_start.year, month=previous_start.month, day=comparable_day)
    return current_start, now, previous_start, previous_end


def _dashboard_year(raw, current_year):
    try:
        year = int(raw)
    except (TypeError, ValueError):
        return current_year
    return year if 2000 <= year <= current_year + 1 else current_year


def _format_madrid_time(value):
    from datetime import timezone
    from zoneinfo import ZoneInfo

    if not value:
        return ''
    # orders.order_date is timestamp without time zone; existing reporting treats it as UTC.
    utc_value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return utc_value.astimezone(ZoneInfo('Europe/Madrid')).strftime('%d/%m %H:%M')


def _delivery_dashboard_ready():
    inspector = inspect(db.engine)
    if not inspector.has_table('delivery_estimate_config') or not inspector.has_table('delivery_holiday_calendar'):
        return False
    columns = {column['name'] for column in inspector.get_columns('delivery_estimate_config')}
    return {'quantity_four_to_five_days', 'quantity_six_or_more_days', 'hinged_product_days'} <= columns


_PENDING_DELIVERY_STATUSES = frozenset({"pendiente", "fabricacion", "pintura", "embalaje", "enviado"})


def _delivery_commitments(db_session, start_date, end_date):
    """Aggregate paid physical units by committed date; the end bound is exclusive."""
    rows = db_session.execute(
        db.select(
            Orders.estimated_delivery_at,
            func.sum(OrderDetails.quantity),
            func.count(Orders.id.distinct()),
        )
        .join(OrderDetails, OrderDetails.order_id == Orders.id)
        .where(
            Orders.estimated_delivery_at >= start_date,
            Orders.estimated_delivery_at < end_date,
            Orders.order_status.in_(_PENDING_DELIVERY_STATUSES),
            OrderDetails.line_type == "physical",
            OrderDetails.quantity > 0,
            or_(
                Orders.confirmed_order_context.has(
                    ConfirmedOrderContext.payment_status == "confirmed"
                ),
                and_(
                    ~Orders.confirmed_order_context.has(),
                    Orders.checkout_session.has(
                        CheckoutSessions.status.in_(FINAL_CHECKOUT_STATUSES)
                    ),
                ),
            ),
        )
        .group_by(Orders.estimated_delivery_at)
    ).all()
    return {day: {'units': int(units), 'orders': int(orders)} for day, units, orders in rows}


def _delivery_dashboard_preview(db_session, config, base_days, range_days, month_offset=0, *, today=None):
    today = today or madrid_today()
    proposed = SimpleNamespace(
        delivery_days=base_days, range_days=range_days, is_active=True,
        quantity_four_to_five_days=config.quantity_four_to_five_days,
        quantity_six_or_more_days=config.quantity_six_or_more_days,
        hinged_product_days=config.hinged_product_days,
    )
    estimate, delivery_day = estimate_with_calendar(db_session, proposed, today=today)
    first_month = today.year * 12 + today.month - 1 + month_offset
    start_year, start_month_zero = divmod(first_month, 12)
    end_year, end_month_zero = divmod(first_month + 2, 12)
    commitments = _delivery_commitments(
        db_session, date(start_year, start_month_zero + 1, 1),
        date(end_year, end_month_zero + 1, 1),
    )
    months = []
    for month_index in (first_month, first_month + 1):
        year, month_zero = divmod(month_index, 12)
        month = month_zero + 1
        holidays = confirmed_holidays(db_session, year, year)
        weeks = []
        for week in calendar.monthcalendar(year, month):
            days = []
            for weekday, day_number in enumerate(week):
                if not day_number:
                    days.append(None)
                    continue
                day = date(year, month, day_number)
                days.append({
                    'day': day_number, 'iso': day.isoformat(), 'today': day == today,
                    'in_range': estimate['start_date'] <= day.isoformat() <= estimate['end_date'],
                    'weekend': weekday >= 5, 'holiday': day in holidays,
                    'commitment': commitments.get(day),
                })
            weeks.append(days)
        months.append({'year': year, 'month': month, 'weeks': weeks})
    return {'estimate': estimate, 'delivery_date': delivery_day.isoformat(),
            'months': months, 'month_offset': month_offset}


# ========================== VISTA PRINCIPAL PROTEGIDA (ÚNICA) ==========================
class SecureAdminIndexView(AdminIndexView):

    def is_accessible(self):
        auth = request.authorization or {}
        return _admin_credentials_valid(auth)

    def inaccessible_callback(self, name, **kwargs):
        return Response(
            'Login required',
            401,
            {'WWW-Authenticate': 'Basic realm="Login Required"'}
        )

    @expose('/')
    def index(self=None, **kwargs):
        self = self or kwargs.get('cls')

        from datetime import datetime, timezone
        from sqlalchemy import func, extract

        delivery_config = delivery_preview = None
        delivery_error = None
        delivery_warning = None
        if not _delivery_dashboard_ready():
            delivery_error = 'La previsión comercial estará disponible tras aplicar su migración.'
        else:
            try:
                delivery_config = active_delivery_config(db.session)
                if delivery_config:
                    delivery_preview = _delivery_dashboard_preview(
                        db.session, delivery_config, delivery_config.delivery_days, delivery_config.range_days)
                    try:
                        sample = SimpleNamespace(quantity=6, product=SimpleNamespace(opening_type='hinged'))
                        estimate_with_calendar(db.session, delivery_config, [sample])
                    except DeliveryCalendarUnavailable as exc:
                        delivery_warning = f'Atención: algunos pedidos no podrán iniciar el pago: {exc}'
                else:
                    delivery_error = 'No hay una configuración de entrega activa.'
            except (ValueError, DeliveryCalendarUnavailable) as exc:
                delivery_error = str(exc)
        delivery_csrf = issue_admin_csrf_token()

        analytics_period_kind = request.args.get('period', 'all')
        analytics_date_from = request.args.get('date_from')
        analytics_date_to = request.args.get('date_to')
        try:
            analytics_period = resolve_commercial_period(
                analytics_period_kind, analytics_date_from, analytics_date_to,
            )
            analytics_indicators = commercial_indicators(db.session, analytics_period)
            analytics_error = None
        except ValueError as exc:
            analytics_indicators = None
            analytics_error = str(exc)

        products_count = db.session.scalar(
            db.select(func.count(Products.id))
        ) or 0

        invoices_count = db.session.scalar(
            db.select(func.count(Invoices.id))
        ) or 0

        users_count = db.session.scalar(
            db.select(func.count(Users.id))
        ) or 0

        orders_count = db.session.scalar(
            db.select(func.count(Orders.id))
        ) or 0

        from zoneinfo import ZoneInfo

        current_year = datetime.now(ZoneInfo('Europe/Madrid')).year
        selected_year = _dashboard_year(request.args.get("year"), current_year)
        earliest, latest = db.session.execute(
            db.select(func.min(Orders.order_date), func.max(Orders.order_date))
        ).one()
        if earliest and latest:
            first_year = earliest.replace(tzinfo=timezone.utc).astimezone(ZoneInfo('Europe/Madrid')).year
            last_year = latest.replace(tzinfo=timezone.utc).astimezone(ZoneInfo('Europe/Madrid')).year
            available_years = list(range(last_year, first_year - 1, -1))
        else:
            available_years = []
        if current_year not in available_years:
            available_years.insert(0, current_year)
        if selected_year not in available_years:
            available_years.append(selected_year)
            available_years.sort(reverse=True)
        monthly_comparison = annual_comparison(db.session, selected_year)
        rank_period_choice = request.args.get('rank_period', 'all')
        rank_sort = request.args.get('rank_sort', 'units')
        try:
            rank_period = resolve_ranking_period(rank_period_choice, available_years)
            ranking = ranked_physical_models(db.session, rank_period, rank_sort)
            rank_error = None
        except ValueError as exc:
            ranking = None
            rank_error = str(exc)
        config_period_choice = request.args.get('config_period', 'all')
        try:
            config_period = resolve_ranking_period(config_period_choice, available_years)
            configurations = configuration_distributions(db.session, config_period)
            config_error = None
        except ValueError as exc:
            configurations = None
            config_error = str(exc)
        ads_period_choice = request.args.get('ads_period', 'all')
        ads_unavailable = not inspect(db.engine).has_table(GoogleAdsImportedMonthlyCost.__tablename__)
        ads_manual_available = inspect(db.engine).has_table(GoogleAdsMonthlySpendChange.__tablename__)
        ads_purchase_available = inspect(db.engine).has_table(GoogleAdsPurchaseMonthly.__tablename__)
        if ads_unavailable:
            ads_available_years = available_years
            ads_data = None
            ads_error = 'La analítica de Google Ads estará disponible cuando se aplique su migración.'
        else:
            ads_years = [month.year for month, _, _, _ in effective_monthly_costs(
                db.session, include_manual=ads_manual_available)]
            ads_available_years = sorted(set(available_years) | set(ads_years), reverse=True)
            try:
                ads_data = ads_dashboard_data(db.session, ads_period_choice, ads_available_years,
                                              include_manual=ads_manual_available)
                purchase_data = purchase_dashboard_data(db.session, ads_data) if ads_purchase_available else None
                ads_error = None
            except ValueError as exc:
                ads_data = None
                purchase_data = None
                ads_error = str(exc)
        if ads_unavailable:
            purchase_data = None

        rows_users = db.session.execute(
            db.select(
                extract('month', Users.created_at).label('month'),
                func.count(Users.id).label('total')
            )
            .where(Users.created_at.isnot(None))
            .where(extract('year', Users.created_at) == selected_year)
            .group_by('month')
            .order_by('month')
        ).all()

        monthly_users = {m: 0 for m in range(1, 13)}
        for r in rows_users:
            monthly_users[int(r.month)] = int(r.total or 0)

        users_monthly_values = [monthly_users[m] for m in range(1, 13)]


        monthly_sales_labels = [
            "Jan", "Feb", "Mar", "Apr", "May", "Jun",
            "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
        ]

        pending_manufacturing = _pending_manufacturing_queue(db.session)
        paint_production = _paint_production_dashboard(db.session)

        recent_orders = db.session.execute(
            db.select(Orders).order_by(Orders.id.desc()).limit(10)
        ).scalars().all()

        recent_invoices = db.session.execute(
            db.select(Invoices).order_by(Invoices.id.desc()).limit(10)
        ).scalars().all()

        html = self.render(
            'admin/dashboard.html',
            admin_view=self,
            metrics={
                'products_count': products_count,
                'orders_count': orders_count,
                'invoices_count': invoices_count,
                'users_count': users_count,
            },
            period_kind=analytics_period_kind,
            date_from=analytics_date_from,
            date_to=analytics_date_to,
            indicators=analytics_indicators,
            error=analytics_error,
            analytics_action_url=self.get_url('.index'),
            recent_orders=recent_orders,
            recent_invoices=recent_invoices,
            monthly_sales_labels=monthly_sales_labels,
            monthly_comparison=monthly_comparison,
            available_years=available_years,
            rank_period_choice=rank_period_choice,
            rank_sort=rank_sort,
            ranking=ranking,
            rank_error=rank_error,
            config_period_choice=config_period_choice,
            configurations=configurations,
            config_error=config_error,
            product_evolution_url=self.get_url('.product_evolution_data'),
            ads_period_choice=ads_period_choice,
            ads_available_years=ads_available_years,
            ads_data=ads_data,
            purchase_data=purchase_data,
            ads_purchase_available=ads_purchase_available,
            ads_purchase_url=self.get_url('.manage_ads_purchases') if ads_purchase_available else None,
            ads_purchase_import_url=self.get_url('.import_ads_purchases') if ads_purchase_available else None,
            ads_error=ads_error,
            ads_unavailable=ads_unavailable,
            ads_import_url=self.get_url('.import_google_ads_csv'),
            ads_monthly_url=self.get_url('.manage_google_ads_monthly') if ads_manual_available else None,
            ads_manual_available=ads_manual_available,
            users_monthly_values=users_monthly_values,
            current_year=current_year,
            selected_year=selected_year,
            tz_es=_format_madrid_time,
            aeat_unified_url=self.get_url('.unified_aeat_ledger'),
            manual_orders_url=url_for('manualorderdraft.index_view'),
            pending_manufacturing=pending_manufacturing,
            paint_production=paint_production,
            delivery_config=delivery_config,
            delivery_preview=delivery_preview,
            delivery_error=delivery_error,
            delivery_warning=delivery_warning,
            delivery_csrf=delivery_csrf,
            delivery_preview_url=self.get_url('.preview_delivery_estimate'),
            delivery_save_url=self.get_url('.save_delivery_estimate'),
        )
        return (html, 400) if analytics_error or rank_error or config_error or (ads_error and not ads_unavailable) else html

    @expose('/delivery-estimate/preview')
    def preview_delivery_estimate(self):
        if not _delivery_dashboard_ready():
            return jsonify({'error': 'La migración de entrega estimada está pendiente.'}), 503
        try:
            config = active_delivery_config(db.session)
            if config is None:
                return jsonify({'error': 'No hay una configuración activa.'}), 404
            base = int(request.args.get('delivery_days', ''))
            width = int(request.args.get('range_days', ''))
            offset = int(request.args.get('month_offset', '0'))
            if not 0 <= base <= 365 or not 0 <= width <= 365 or not -12 <= offset <= 36:
                raise ValueError('Los plazos o el mes solicitado no son válidos.')
            return jsonify(_delivery_dashboard_preview(db.session, config, base, width, offset))
        except (ValueError, DeliveryCalendarUnavailable) as exc:
            return jsonify({'error': str(exc)}), 400

    @expose('/delivery-estimate/save', methods=['POST'])
    def save_delivery_estimate(self):
        supplied = request.form.get('csrf_token')
        if not valid_admin_csrf_token(supplied):
            return jsonify({'error': 'Formulario caducado. Recarga la página.'}), 400
        if not _delivery_dashboard_ready():
            return jsonify({'error': 'La migración de entrega estimada está pendiente.'}), 503
        try:
            config = active_delivery_config(db.session)
            if config is None:
                return jsonify({'error': 'No hay una configuración activa.'}), 409
            base = int(request.form.get('delivery_days', ''))
            width = int(request.form.get('range_days', ''))
            old_base = int(request.form.get('original_delivery_days', ''))
            old_width = int(request.form.get('original_range_days', ''))
            if not 0 <= base <= 365 or not 0 <= width <= 365:
                raise ValueError('Los plazos deben estar entre 0 y 365 días.')
            if (config.delivery_days, config.range_days) != (old_base, old_width):
                return jsonify({'error': 'Los plazos cambiaron en otra sesión. Recarga la página.'}), 409
            preview = _delivery_dashboard_preview(db.session, config, base, width)
            updated = db.session.execute(
                update(DeliveryEstimateConfig)
                .where(DeliveryEstimateConfig.id == config.id,
                       DeliveryEstimateConfig.is_active.is_(True),
                       DeliveryEstimateConfig.delivery_days == old_base,
                       DeliveryEstimateConfig.range_days == old_width)
                .values(delivery_days=base, range_days=width)
                .execution_options(synchronize_session=False)
            )
            if updated.rowcount != 1:
                db.session.rollback()
                return jsonify({'error': 'Los plazos cambiaron en otra sesión. Recarga la página.'}), 409
            db.session.commit()
            revalidated = revalidate_delivery_estimate_cache(current_app.logger)
            return jsonify({'saved': True, 'preview': preview, 'cache_revalidated': revalidated})
        except (ValueError, DeliveryCalendarUnavailable) as exc:
            db.session.rollback()
            return jsonify({'error': str(exc)}), 400
        except Exception:
            db.session.rollback()
            current_app.logger.exception('delivery_dashboard_save_failed')
            return jsonify({'error': 'No se han podido guardar los plazos.'}), 500

    @expose('/ads-import', methods=['GET', 'POST'])
    def import_google_ads_csv(self):
        if not inspect(db.engine).has_table(GoogleAdsImportedMonthlyCost.__tablename__):
            return Response('La importación requiere aplicar primero la migración de Google Ads.', status=503)
        token = issue_admin_csrf_token()
        error = result = None
        status = 200
        if request.method == 'POST':
            if not valid_admin_csrf_token(request.form.get('csrf_token')):
                error, status = 'Formulario caducado. Vuelve a cargar la página.', 400
            else:
                uploaded = request.files.get('cost_csv')
                try:
                    if not uploaded or not uploaded.filename or not uploaded.filename.lower().endswith('.csv'):
                        raise ValueError('Selecciona un archivo CSV.')
                    rows = parse_monthly_cost_csv(uploaded.read(MAX_BYTES + 1))
                    result = import_monthly_costs(db.session, rows, uploaded.filename,
                        replace_existing=request.form.get('replace_existing') == 'yes')
                except ValueError as exc:
                    db.session.rollback()
                    error, status = str(exc), 400
                except Exception:
                    db.session.rollback()
                    current_app.logger.error('Google Ads CSV import failed')
                    error, status = 'No se pudo importar el CSV.', 500
        html = self.render('admin/google_ads_csv_import.html', csrf_token=token,
                           error=error, result=result, dashboard_url=self.get_url('.index'))
        return (html, status) if status != 200 else html

    @expose('/ads-monthly', methods=['GET', 'POST'])
    def manage_google_ads_monthly(self):
        if not all(inspect(db.engine).has_table(name) for name in (
                GoogleAdsImportedMonthlyCost.__tablename__, GoogleAdsMonthlySpend.__tablename__,
                GoogleAdsMonthlySpendChange.__tablename__)):
            return Response('La gestión manual requiere aplicar primero su migración.', status=503)
        token = issue_admin_csrf_token()
        error = None
        status = 200
        if request.method == 'POST':
            if not valid_admin_csrf_token(request.form.get('csrf_token')):
                error, status = 'Formulario caducado. Vuelve a cargar la página.', 400
            else:
                try:
                    action = request.form.get('action')
                    if action not in ('add', 'edit'):
                        raise ValueError('Acción no válida.')
                    save_manual_cost(db.session, request.form.get('month'),
                                     request.form.get('amount'), editing=action == 'edit')
                    return redirect(self.get_url('.manage_google_ads_monthly'))
                except ValueError as exc:
                    db.session.rollback()
                    error, status = str(exc), 400
                except Exception:
                    db.session.rollback()
                    current_app.logger.error('Google Ads manual cost save failed')
                    error, status = 'No se pudo guardar el gasto.', 500
        months = effective_monthly_costs(db.session)
        legacy = unconfirmed_manual_costs(db.session)
        selected = request.args.get('edit') or (request.form.get('month') if
                    request.method == 'POST' and request.form.get('action') == 'edit' else None)
        if selected and not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', selected):
            return Response('Mes no válido.', status=400)
        current = next((entry for entry in months if entry[0].strftime('%Y-%m') == selected), None)
        if selected and current is None:
            current = next(((date(row.year, row.month, 1), 'Manual anterior sin confirmar',
                             row.amount, row) for row in legacy
                            if f'{row.year:04d}-{row.month:02d}' == selected), None)
        if selected and current is None:
            return Response('El mes no existe.', status=404)
        changes = db.session.scalars(db.select(GoogleAdsMonthlySpendChange).order_by(
            GoogleAdsMonthlySpendChange.changed_at.desc(), GoogleAdsMonthlySpendChange.id.desc()
        ).limit(30)).all()
        html = self.render('admin/google_ads_monthly.html', csrf_token=token, error=error,
                           months=months, legacy=legacy, current=current, changes=changes,
                           dashboard_url=self.get_url('.index'),
                           import_url=self.get_url('.import_google_ads_csv'))
        return (html, status) if status != 200 else html

    @expose('/ads-purchases-import', methods=['GET', 'POST'])
    def import_ads_purchases(self):
        if not inspect(db.engine).has_table(GoogleAdsPurchaseMonthly.__tablename__):
            return Response('La importación de compras requiere su migración.', status=503)
        token = issue_admin_csrf_token()
        error = result = None
        status = 200
        if request.method == 'POST':
            if not valid_admin_csrf_token(request.form.get('csrf_token')):
                error, status = 'Formulario caducado. Vuelve a cargar la página.', 400
            else:
                uploaded = request.files.get('purchase_csv')
                try:
                    if not uploaded or not uploaded.filename or not uploaded.filename.lower().endswith('.csv'):
                        raise ValueError('Selecciona un archivo CSV.')
                    rows = parse_purchase_csv(uploaded.read(PURCHASE_MAX_BYTES + 1))
                    result = import_purchase_months(db.session, rows, uploaded.filename,
                        replace_existing=request.form.get('replace_existing') == 'yes')
                except ValueError as exc:
                    db.session.rollback()
                    error, status = str(exc), 400
                except Exception:
                    db.session.rollback()
                    current_app.logger.error('Google Ads purchase CSV import failed')
                    error, status = 'No se pudo importar el CSV.', 500
        html = self.render('admin/google_ads_purchase_import.html', csrf_token=token,
                           error=error, result=result, dashboard_url=self.get_url('.index'))
        return (html, status) if status != 200 else html

    @expose('/ads-purchases', methods=['GET', 'POST'])
    def manage_ads_purchases(self):
        if not inspect(db.engine).has_table(GoogleAdsPurchaseMonthly.__tablename__):
            return Response('La gestión de compras requiere su migración.', status=503)
        token = issue_admin_csrf_token()
        error = None
        status = 200
        if request.method == 'POST':
            if not valid_admin_csrf_token(request.form.get('csrf_token')):
                error, status = 'Formulario caducado. Vuelve a cargar la página.', 400
            else:
                try:
                    if request.form.get('action') not in ('add', 'edit'):
                        raise ValueError('Acción no válida.')
                    save_manual_purchase(db.session, request.form.get('month'),
                        request.form.get('conversions'), request.form.get('value_eur'),
                        editing=request.form.get('action') == 'edit')
                    return redirect(self.get_url('.manage_ads_purchases'))
                except ValueError as exc:
                    db.session.rollback()
                    error, status = str(exc), 400
                except Exception:
                    db.session.rollback()
                    current_app.logger.error('Google Ads purchase manual save failed')
                    error, status = 'No se pudo guardar el mes.', 500
        months = db.session.execute(db.select(GoogleAdsPurchaseMonthly).order_by(
            GoogleAdsPurchaseMonthly.year.desc(), GoogleAdsPurchaseMonthly.month.desc())).scalars().all()
        selected = request.args.get('edit')
        if selected and not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', selected):
            return Response('Mes no válido.', status=400)
        current = next((row for row in months if f'{row.year:04d}-{row.month:02d}' == selected), None)
        if selected and current is None:
            return Response('El mes no existe.', status=404)
        html = self.render('admin/google_ads_purchases.html', csrf_token=token, error=error,
                           months=months, current=current, dashboard_url=self.get_url('.index'),
                           import_url=self.get_url('.import_ads_purchases'))
        return (html, status) if status != 200 else html

    @expose('/product-evolution-data')
    def product_evolution_data(self):
        try:
            year = int(request.args['year'])
            raw_ids = request.args.getlist('product_id')
            product_ids = [int(value) for value in raw_ids] if raw_ids else None
            return jsonify(product_evolution(db.session, year, product_ids))
        except (KeyError, ValueError):
            return jsonify({'error': 'Selecciona un año y hasta cinco productos válidos.'}), 400

    @expose('/libro-aeat', methods=['GET', 'POST'])
    def unified_aeat_ledger(self):
        from datetime import datetime, timezone

        current_year = datetime.now(timezone.utc).year
        if request.method == 'GET':
            return self.render(
                'admin/aeat_unified_ledger_form.html',
                current_year=current_year,
                action_url=self.get_url('.unified_aeat_ledger'),
                cancel_url=self.get_url('.index'),
            )

        try:
            year = int(request.form.get('year', ''))
        except (TypeError, ValueError):
            year = 0
        period = (request.form.get('period') or '').strip()
        if year < 1000 or year > 9999 or period not in {'1T', '2T', '3T', '4T'}:
            flash('Selecciona un ejercicio y periodo AEAT validos.', 'error')
            return redirect(self.get_url('.unified_aeat_ledger'))

        sales_entries = (
            db.session.query(AccountingEntry)
            .filter_by(entry_type=AccountingEntry.ENTRY_TYPE_SALE)
            .order_by(
                AccountingEntry.invoice_date.asc(),
                AccountingEntry.invoice_number.asc(),
                AccountingEntry.id.asc(),
            )
            .all()
        )
        supplier_invoices = (
            db.session.query(SupplierInvoice)
            .filter_by(status=SupplierInvoice.STATUS_REGISTERED)
            .order_by(SupplierInvoice.id.asc())
            .all()
        )
        filename = f'metalwolft_aeat_{year}_{period}.xlsx'
        output_path = os.path.join(_admin_accounting_export_folder(), filename)

        try:
            result = export_aeat_unified_ledger(
                sales_entries,
                supplier_invoices,
                year=year,
                period=period,
                output_path=output_path,
                overwrite=True,
            )
            return send_file(
                result.output_path,
                as_attachment=True,
                download_name=result.filename,
                mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )
        except AeatUnifiedLedgerError as exc:
            current_app.logger.warning('Flask Admin unified AEAT ledger export rejected: %s', exc)
            flash(f'No se puede generar el libro AEAT conjunto: {exc}', 'error')
        except Exception:
            current_app.logger.exception('Unexpected Flask Admin unified AEAT ledger export error')
            flash('No se ha podido generar el libro AEAT conjunto.', 'error')

        return redirect(self.get_url('.unified_aeat_ledger'))


# ========================== BASE SEGURA PARA MODELOS ==========================
class SecureModelView(ModelView):
    def is_accessible(self):
        auth = request.authorization or {}
        return _admin_credentials_valid(auth)

    def inaccessible_callback(self, name, **kwargs):
        return Response('Login required', 401, {'WWW-Authenticate': 'Basic realm="Login Required"'})


class CommercialAnalyticsView(BaseView):
    def is_visible(self):
        return False

    def is_accessible(self):
        return _admin_credentials_valid(request.authorization or {})

    def inaccessible_callback(self, name, **kwargs):
        return Response('Login required', 401, {'WWW-Authenticate': 'Basic realm="Login Required"'})

    @expose('/')
    def index(self):
        period_kind = request.args.get('period', 'all')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        try:
            period = resolve_commercial_period(period_kind, date_from, date_to)
        except ValueError as exc:
            return self.render(
                'admin/commercial_analytics.html', period_kind=period_kind,
                date_from=date_from, date_to=date_to, indicators=None,
                error=str(exc), analytics_action_url=self.get_url('.index'),
            ), 400
        return self.render(
            'admin/commercial_analytics.html', period_kind=period_kind,
            date_from=date_from, date_to=date_to,
            indicators=commercial_indicators(db.session, period), error=None,
            analytics_action_url=self.get_url('.index'),
        )


# ========================== SAFE MODEL VIEW (CON PAPELERA Y MASIVO) ==========================
class SafeModelView(SecureModelView):
    """
    Igual que SecureModelView pero con icono de borrar por fila
    y borrado masivo habilitado.
    """
    can_delete = True
    form_base_class = SecureForm
    action_disallowed_list = []   # asegura que 'delete' esté permitido


_PAINT_ADMIN_TRANSLATIONS = gettext.translation(
    'admin', admin_translations.__path__[0], languages=['es']
)


def _paint_gettext(message, **variables):
    translated = _PAINT_ADMIN_TRANSLATIONS.gettext(message)
    return translated % variables if variables else translated


def _paint_ngettext(singular, plural, count, **variables):
    variables.setdefault('num', count)
    return _PAINT_ADMIN_TRANSLATIONS.ngettext(singular, plural, count) % variables


class PaintSpanishForm(SecureForm):
    def _get_translations(self):
        return get_wtforms_translations(['es'])


class PaintSpanishViewMixin:
    def render(self, template, **kwargs):
        self._template_args['_gettext'] = _paint_gettext
        self._template_args['_ngettext'] = _paint_ngettext
        return super().render(template, **kwargs)


def _format_paint_liters(value):
    return f'{value:.3f}'.rstrip('0').rstrip('.') or '0'


_PAINT_CONSUMPTION_FIELDS = ('enamel_liters_per_unit', 'primer_liters_per_unit',
                             'automatic_consumption_enabled', 'preferred_primer_reference_id')


class PaintConsumptionConfigAdminView(PaintSpanishViewMixin, SafeModelView):
    can_create = False
    can_delete = False
    form_base_class = PaintSpanishForm
    column_list = _PAINT_CONSUMPTION_FIELDS
    form_columns = _PAINT_CONSUMPTION_FIELDS
    column_labels = {
        'enamel_liters_per_unit': 'Consumo medio de esmalte (L/reja)',
        'primer_liters_per_unit': 'Consumo medio de imprimación (L/reja)',
        'automatic_consumption_enabled': 'Consumo automático al pasar a Embalaje',
        'preferred_primer_reference_id': 'Referencia habitual de imprimación',
    }
    form_args = {
        field: {'validators': [validators.InputRequired(), validators.NumberRange(min=Decimal('0.001'))]}
        for field in _PAINT_CONSUMPTION_FIELDS
    }
    form_extra_fields = {
        'automatic_consumption_enabled': BooleanField('Consumo automático al pasar a Embalaje',
                                                      validators=[validators.Optional()]),
        'preferred_primer_reference_id': SelectField('Referencia habitual de imprimación',
                                                      coerce=int, choices=[(0, 'Sin preferencia')]),
    }

    def edit_form(self, obj=None):
        form = super().edit_form(obj)
        form.preferred_primer_reference_id.choices = [(0, 'Sin preferencia')] + [
            (reference.id, str(reference)) for reference in self.session.scalars(
                db.select(PaintReference).where(PaintReference.is_active.is_(True))
                .order_by(PaintReference.brand_range, PaintReference.color_name)
            ) if paint_category(reference.category) == 'imprimacion'
        ]
        if obj is not None and not request.form:
            form.preferred_primer_reference_id.data = obj.preferred_primer_reference_id or 0
        return form

    def on_model_change(self, form, model, is_created):
        model.preferred_primer_reference_id = model.preferred_primer_reference_id or None
        if model.preferred_primer_reference_id is not None:
            reference = self.session.get(PaintReference, model.preferred_primer_reference_id)
            if reference is None or not reference.is_active or paint_category(reference.category) != 'imprimacion':
                raise ValueError('Selecciona una referencia activa de imprimación.')
        return super().on_model_change(form, model, is_created)


def _paint_reference_format(view, context, model, name):
    liters = getattr(model, name)
    formatted = _format_paint_liters(liters)
    if liters >= Decimal('100'):
        return Markup(f'{formatted} <small class="mw-paint-price__warning" title="El formato está almacenado en litros; comprueba si querías introducir mililitros.">Revisar unidad</small>')
    return formatted


def _paint_reference_identity(view, context, model, name):
    return Markup(
        f'<span class="mw-paint-name"><strong>{escape(model.color_name)}</strong>'
        f'<small>{escape(model.brand_range)}</small></span>'
    )


def _paint_reference_price(view, context, model, name):
    summary = getattr(g, 'paint_reference_prices', {}).get(model.id)
    if not summary or summary['unit_price'] is None:
        return Markup('<span class="mw-paint-price__muted" title="Sin precio conocido" aria-label="Sin precio conocido">—</span>')
    unit_price = Decimal(summary['unit_price'])
    if model.purchase_format_liters >= Decimal('100'):
        return Markup('<span class="mw-paint-price__warning">Revisar unidad</span>')
    equivalent = (unit_price * model.purchase_format_liters).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    capacity = (
        f'{model.purchase_format_liters * 1000:.0f} ml'
        if model.purchase_format_liters < 1
        else f'{_format_paint_liters(model.purchase_format_liters).replace(".", ",")} L'
    )
    formatted_equivalent = f'{equivalent:.2f}'.replace('.', ',')
    return Markup(f'<span class="mw-paint-price"><strong>{formatted_equivalent} €</strong><small>{capacity}</small></span>')


def _paint_reference_unit_price(view, context, model, name):
    summary = getattr(g, 'paint_reference_prices', {}).get(model.id)
    if not summary or summary['unit_price'] is None:
        return Markup('<span class="mw-paint-price__muted">—</span>')
    unit_price = Decimal(summary['unit_price'])
    unit = f'{unit_price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):.2f}'.replace('.', ',')
    parts = [f'<strong>{unit} €/L</strong>']
    if summary['source'] == 'purchase':
        purchased_at = summary['last_purchase_at']
        from zoneinfo import ZoneInfo
        purchased_at = purchased_at.replace(tzinfo=timezone.utc) if purchased_at.tzinfo is None else purchased_at
        parts.append(f'<small>Compra: {purchased_at.astimezone(ZoneInfo("Europe/Madrid")):%d/%m/%Y}</small>')
    else:
        balance = summary['balance']
        if balance['accredited_liters'] and balance['estimated_liters']:
            source = 'mixta (acreditada y estimada)'
        elif balance['estimated_liters']:
            source = 'estimada'
        else:
            source = 'acreditada'
        suffix = ' · parcial' if balance['unknown_liters'] else ''
        description = f'Referencia provisional {source}{suffix}'
        parts.append(f'<small title="{description}" aria-label="{description}">Provisional</small>')
    return Markup('<span class="mw-paint-price">' + ''.join(parts) + '</span>')


def _paint_reference_change(view, context, model, name):
    summary = getattr(g, 'paint_reference_prices', {}).get(model.id)
    change = summary['change_percent'] if summary else None
    if change is None:
        return Markup('<span class="mw-paint-price__muted">—</span>')
    if change == 0:
        return Markup('<span class="mw-paint-price__muted">0,00 %</span>')
    magnitude = abs(change).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    displayed = f'{magnitude:.2f}'.replace('.', ',') if magnitude else '&lt;0,01'
    direction = 'up' if change > 0 else 'down'
    sign = '+' if change > 0 else '−'
    return Markup(f'<span class="mw-paint-price__change mw-paint-price__change--{direction}">{sign}{displayed} %</span>')


class PaintReferenceAdminView(PaintSpanishViewMixin, SafeModelView):
    can_delete = False
    form_base_class = PaintSpanishForm
    extra_css = ['/static/admin/paint_reference_prices.css']
    column_extra_row_actions = [
        EndpointLinkRowAction('glyphicon glyphicon-duplicate', '.create_view',
                              title='Duplicar pintura', id_arg='duplicate_id'),
    ]
    column_list = ("color_name", "purchase_price", "unit_price", "price_change", "brand_range", "ral_code", "finish", "texture", "paint_type", "category", "purchase_format_liters", "minimum_stock_liters", "supplier", "is_active", "id")
    column_formatters = {
        'color_name': _paint_reference_identity,
        'purchase_format_liters': _paint_reference_format,
        'purchase_price': _paint_reference_price,
        'unit_price': _paint_reference_unit_price,
        'price_change': _paint_reference_change,
        'minimum_stock_liters': lambda view, context, model, name: _format_paint_liters(getattr(model, name)),
    }
    column_labels = {
        'id': 'Identificador', 'brand_range': 'Marca y gama', 'color_name': 'Nombre del color',
        'ral_code': 'Código RAL', 'finish': 'Acabado', 'texture': 'Textura',
        'paint_type': 'Tipo de pintura', 'category': 'Categoría',
        'purchase_format_liters': 'Formato de compra (L)',
        'purchase_price': 'Precio compra sin IVA', 'unit_price': 'Precio por litro', 'price_change': 'Variación',
        'minimum_stock_liters': 'Stock mínimo (L)', 'supplier': 'Proveedor',
        'notes': 'Observaciones', 'is_active': 'Activa',
    }
    form_excluded_columns = ("color_links", "movements")
    form_args = {
        "purchase_format_liters": {"validators": [validators.NumberRange(min=Decimal("0.001"), message='Introduce un formato de compra mayor que cero.')]},
        "minimum_stock_liters": {"validators": [validators.NumberRange(min=Decimal("0"), message='El stock mínimo no puede ser negativo.')]},
    }

    def get_list_columns(self):
        short_labels = {'color_name': 'Pintura', 'purchase_price': 'Envase',
                        'unit_price': '€/L', 'price_change': 'Var.', 'id': 'ID'}
        return [(column, short_labels.get(column, label)) for column, label in super().get_list_columns()]

    def get_list(self, page, sort_column, sort_desc, search, filters, execute=True, page_size=None):
        count, models = super().get_list(page, sort_column, sort_desc, search, filters, execute, page_size)
        if execute:
            g.paint_reference_prices = reference_price_summaries(db.session, (model.id for model in models))
        return count, models

    def create_form(self, obj=None):
        form = super().create_form(obj)
        if request.method == 'GET' and 'duplicate_id' in request.args:
            reference = db.session.get(PaintReference, request.args.get('duplicate_id', type=int))
            if reference is None:
                abort(404)
            for name in ('brand_range', 'color_name', 'ral_code', 'finish', 'texture',
                         'paint_type', 'category', 'purchase_format_liters',
                         'minimum_stock_liters', 'supplier', 'notes', 'is_active'):
                getattr(form, name).data = getattr(reference, name)
        return form

    def delete_model(self, model):
        return False


class PaintColorLinkAdminView(PaintSpanishViewMixin, SafeModelView):
    form_base_class = PaintSpanishForm
    form_extra_fields = {
        'is_preferred': BooleanField('Preferida para consumo automático', validators=[validators.Optional()]),
    }
    column_list = ("reference", "commercial_color_code", "is_preferred")
    column_labels = {
        'id': 'Identificador', 'reference': 'Pintura', 'reference_id': 'Pintura',
        'commercial_color_code': 'Color comercial',
        'is_preferred': 'Preferida para consumo automático',
    }
    form_choices = {
        "commercial_color_code": [(code, rule["label"]) for code, rule in CONFIGURATOR_COLORS.items()]
    }

    def on_model_change(self, form, model, is_created):
        if model.commercial_color_code not in CONFIGURATOR_COLORS:
            raise ValueError("El color comercial no existe.")
        if model.is_preferred and not _reference_matches(self.session, model.reference, 'enamel',
                                                         model.commercial_color_code, require_link=False):
            raise ValueError('La referencia preferida debe ser un esmalte activo compatible con el acabado.')
        return super().on_model_change(form, model, is_created)


_PAINT_ACTIONS = {
    "initial": "Inventario inicial",
    "purchase": "Entrada por compra",
    "consumption": "Consumo",
    "loss": "Pérdida o desperdicio",
    "count": "Ajuste por recuento",
}


class PaintInventoryAdminView(PaintSpanishViewMixin, BaseView):
    def is_accessible(self):
        return _admin_credentials_valid(request.authorization or {})

    def inaccessible_callback(self, name, **kwargs):
        return Response('Login required', 401, {'WWW-Authenticate': 'Basic realm="Login Required"'})

    @expose('/')
    def index(self):
        rows = db.session.execute(
            db.select(PaintReference, func.coalesce(func.sum(PaintMovement.quantity_liters), 0), func.count(PaintMovement.id))
            .outerjoin(PaintMovement, PaintMovement.reference_id == PaintReference.id)
            .group_by(PaintReference.id)
            .order_by(PaintReference.brand_range, PaintReference.color_name, PaintReference.id)
        ).all()
        active_rows = [row for row in rows if row[0].is_active]
        balances = valuation_balances(db.session, {reference.id: stock for reference, stock, _ in rows})
        prices = {}
        if active_rows:
            priced_movements = db.session.execute(
                db.select(PaintMovement).where(
                    PaintMovement.reference_id.in_([reference.id for reference, _, _ in active_rows]),
                    PaintMovement.movement_type == 'purchase',
                    PaintMovement.acquisition_cost.is_not(None),
                ).order_by(PaintMovement.occurred_at, PaintMovement.id)
            ).scalars()
            for movement in priced_movements:
                price = Decimal(movement.acquisition_cost) / Decimal(movement.quantity_liters)
                prices.setdefault(movement.reference_id, []).append(price)
        from zoneinfo import ZoneInfo
        month_start = datetime.now(ZoneInfo('Europe/Madrid')).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        monthly_entries = db.session.execute(
            db.select(PaintMovement, PaintValuationEntry).outerjoin(
                PaintValuationEntry, PaintValuationEntry.movement_id == PaintMovement.id
            ).where(PaintMovement.occurred_at >= month_start.astimezone(timezone.utc))
        ).all()
        monthly = {'purchases': Decimal('0'), 'consumption': Decimal('0'), 'loss': Decimal('0'),
                   'unpriced_purchases': 0, 'unpriced_consumption': False, 'unpriced_loss': False}
        for movement, entry in monthly_entries:
            if movement.movement_type == 'purchase':
                if movement.acquisition_cost is None:
                    monthly['unpriced_purchases'] += 1
                else:
                    monthly['purchases'] += Decimal(movement.acquisition_cost)
            elif movement.movement_type in {'consumption', 'loss'}:
                if entry is not None:
                    monthly[movement.movement_type] -= Decimal(entry.accredited_value_delta) + Decimal(entry.estimated_value_delta)
                if entry is None or -Decimal(entry.accredited_liters_delta) - Decimal(entry.estimated_liters_delta) < -Decimal(movement.quantity_liters):
                    monthly[f'unpriced_{movement.movement_type}'] = True
        inventory_value = sum((balance['known_value'] for balance in balances.values()), Decimal('0'))
        unknown_liters = sum((balance['unknown_liters'] for balance in balances.values()), Decimal('0'))
        estimated_value = sum((balance['estimated_value'] for balance in balances.values()), Decimal('0'))
        swatches = {}
        if rows:
            links = db.session.execute(
                db.select(PaintColorLink).where(
                    PaintColorLink.reference_id.in_([reference.id for reference, _, _ in rows])
                ).order_by(PaintColorLink.id)
            ).scalars()
            for link in links:
                swatch = _PRODUCTION_QUEUE_COLOR_SWATCHES.get(link.commercial_color_code)
                if swatch and link.reference_id not in swatches:
                    swatches[link.reference_id] = swatch
        pending_issue_count = db.session.scalar(db.select(func.count(PaintAutoConsumptionIssue.id)).where(
            PaintAutoConsumptionIssue.resolved_at.is_(None)
        ))
        return self.render('admin/paint_inventory.html', format_liters=_format_paint_liters,
                           pending_issue_count=pending_issue_count,
                           inventory_value=inventory_value, unknown_liters=unknown_liters,
                           estimated_value=estimated_value, monthly=monthly, rows=[
            {
                'reference': reference,
                'stock': Decimal(stock).quantize(Decimal('0.001')),
                'status': 'Agotado' if not stock else 'Stock bajo' if stock <= reference.minimum_stock_liters else 'Disponible',
                'movement_count': movement_count,
                'valuation': balances[reference.id],
                'last_price': prices.get(reference.id, [None])[-1],
                'price_change': (
                    (prices[reference.id][-1] / prices[reference.id][-2] - 1) * 100
                    if len(prices.get(reference.id, [])) > 1 and prices[reference.id][-2] else None
                ),
                'swatch': swatches.get(reference.id),
                'category_filter': paint_category(reference.category),
                'is_spray': any(
                    token in str(value or '').casefold()
                    for value in (reference.category, reference.paint_type)
                    for token in ('spray', 'aerosol')
                ),
            }
            for reference, stock, movement_count in active_rows
        ])

    @expose('/<int:reference_id>/historico/')
    def history(self, reference_id):
        reference = db.session.get(PaintReference, reference_id)
        if reference is None:
            return ('Referencia no encontrada', 404)
        movements = db.session.execute(
            db.select(PaintMovement).where(PaintMovement.reference_id == reference_id)
            .order_by(PaintMovement.occurred_at.desc(), PaintMovement.id.desc())
        ).scalars().all()
        entries = db.session.execute(
            db.select(PaintValuationEntry).where(PaintValuationEntry.reference_id == reference_id)
            .order_by(PaintValuationEntry.occurred_at.desc(), PaintValuationEntry.id.desc())
        ).scalars().all()
        by_movement = {entry.movement_id: entry for entry in entries if entry.movement_id is not None}
        price_history = purchase_prices(db.session, reference_id)
        from zoneinfo import ZoneInfo
        return self.render('admin/paint_inventory_history.html', reference=reference,
                           valuations=[entry for entry in entries if entry.movement_id is None],
                           price_history=price_history, balance=valuation_balance(db.session, reference_id), movements=[
            {
                'movement': movement,
                'valuation': by_movement.get(movement.id),
                'date': (movement.occurred_at.replace(tzinfo=timezone.utc) if movement.occurred_at.tzinfo is None else movement.occurred_at)
                .astimezone(ZoneInfo('Europe/Madrid')).strftime('%d/%m/%Y %H:%M'),
            }
            for movement in movements
        ])

    @expose('/<int:reference_id>/<kind>/', methods=['GET', 'POST'])
    def record(self, reference_id, kind):
        if kind not in _PAINT_ACTIONS:
            return ('Operación no disponible', 404)
        reference = db.session.get(PaintReference, reference_id)
        if reference is None or not reference.is_active:
            return ('Referencia no disponible', 404)
        if request.method == 'POST':
            if not valid_admin_csrf_token(request.form.get('csrf_token')):
                return ('Token CSRF no válido o caducado', 400)
            request_key = request.form.get('request_key', '')
            if not 16 <= len(request_key) <= 64:
                return ('Operación no válida', 400)
            existing = db.session.scalar(db.select(PaintMovement).where(PaintMovement.request_key == request_key))
            if existing is not None:
                if existing.reference_id != reference_id:
                    return ('Operación no válida', 400)
                flash('Esta operación ya estaba registrada.', 'info')
                return redirect(self.get_url('.history', reference_id=reference_id))
            try:
                reason = (request.form.get('reason') or _PAINT_ACTIONS[kind]).strip()
                if kind == 'purchase':
                    movement = record_paint_purchase(
                        db.session, reference_id=reference_id,
                        bottle_count=request.form.get('bottle_count'),
                        capacity_liters=request.form.get('capacity_liters'),
                        acquisition_cost=request.form.get('acquisition_cost') or None,
                        purchase_supplier=request.form.get('purchase_supplier') or None,
                        purchase_invoice_number=request.form.get('purchase_invoice_number') or None,
                        reason=reason, request_key=request_key,
                    )
                elif kind == 'count':
                    movement = record_paint_count(
                        db.session, reference_id=reference_id,
                        observed_liters=request.form.get('observed_liters'),
                        reason=reason, request_key=request_key,
                    )
                else:
                    quantity = request.form.get('quantity_liters')
                    if kind in {'consumption', 'loss'}:
                        quantity = -Decimal(quantity)
                    movement = record_paint_movement(
                        db.session, reference_id=reference_id, movement_type=kind,
                        quantity_liters=quantity, reason=reason, request_key=request_key,
                    )
                db.session.commit()
            except (ValueError, TypeError, InvalidOperation, IntegrityError) as exc:
                db.session.rollback()
                duplicate = db.session.scalar(db.select(PaintMovement).where(PaintMovement.request_key == request_key))
                if duplicate is not None and duplicate.reference_id == reference_id:
                    flash('Esta operación ya estaba registrada.', 'info')
                    return redirect(self.get_url('.history', reference_id=reference_id))
                flash('No se pudo registrar el movimiento: comprueba los datos y el saldo disponible.', 'error')
                current_app.logger.info('Paint inventory operation rejected: %s', type(exc).__name__)
                return self._render_record(reference, kind, status=400)
            if movement is None:
                flash('El recuento coincide con el saldo: no se creó ningún movimiento.', 'info')
            else:
                flash(f'Movimiento registrado. Saldo anterior: {movement.previous_stock_liters:.3f} L. Saldo nuevo: {movement.resulting_stock_liters:.3f} L.', 'success')
            return redirect(self.get_url('.history', reference_id=reference_id))
        return self._render_record(reference, kind)

    @expose('/<int:reference_id>/valoracion/', methods=['GET', 'POST'])
    def value_stock(self, reference_id):
        reference = db.session.get(PaintReference, reference_id)
        if reference is None or not reference.is_active:
            return ('Referencia no disponible', 404)
        if request.method == 'POST':
            if not valid_admin_csrf_token(request.form.get('csrf_token')):
                return ('Token CSRF no válido o caducado', 400)
            request_key = request.form.get('request_key', '')
            try:
                mode = request.form.get('mode')
                if mode == 'opening':
                    valuation_input = request.form.get('valuation_input', 'direct')
                    if valuation_input == 'container':
                        capacity_choice = request.form.get('capacity_choice')
                        if capacity_choice == 'other':
                            capacity = request.form.get('custom_capacity_liters')
                        elif capacity_choice in {'0.750', '1.000', '4.000'}:
                            capacity = capacity_choice
                        else:
                            raise ValueError('Invalid container capacity.')
                        _, total_cost = container_valuation_cost(
                            request.form.get('quantity_liters'), capacity,
                            request.form.get('container_price'),
                        )
                    elif valuation_input == 'direct':
                        total_cost = request.form.get('total_cost')
                    else:
                        raise ValueError('Invalid valuation input mode.')
                    record_stock_valuation(
                        db.session, reference_id=reference_id,
                        quantity_liters=request.form.get('quantity_liters'),
                        total_cost=total_cost,
                        basis=request.form.get('basis'), reason=request.form.get('reason'),
                        request_key=request_key,
                    )
                elif mode == 'correction':
                    record_value_correction(
                        db.session, reference_id=reference_id,
                        value_delta=request.form.get('value_delta'),
                        basis=request.form.get('basis'), reason=request.form.get('reason'),
                        request_key=request_key,
                    )
                elif mode == 'accredit':
                    accredit_estimate(
                        db.session, reference_id=reference_id,
                        quantity_liters=request.form.get('quantity_liters'),
                        reason=request.form.get('reason'), request_key=request_key,
                    )
                else:
                    raise ValueError('Unknown valuation operation.')
                db.session.commit()
            except (ValueError, TypeError, InvalidOperation, IntegrityError):
                db.session.rollback()
                if db.session.scalar(db.select(PaintValuationEntry.id).where(PaintValuationEntry.request_key == request_key)):
                    flash('Esta valoración ya estaba registrada.', 'info')
                    return redirect(self.get_url('.history', reference_id=reference_id))
                flash('No se pudo registrar la valoración. Revisa litros, coste y motivo.', 'error')
                return self._render_valuation(reference, status=400)
            flash('Valoración registrada sin modificar las existencias físicas.', 'success')
            return redirect(self.get_url('.history', reference_id=reference_id))
        return self._render_valuation(reference)

    def _render_valuation(self, reference, *, status=200):
        return self.render(
            'admin/paint_inventory_valuation.html', reference=reference,
            balance=valuation_balance(db.session, reference.id),
            csrf_token=issue_admin_csrf_token(), request_key=secrets.token_urlsafe(32),
            format_liters=_format_paint_liters,
        ), status

    def _render_record(self, reference, kind, *, status=200):
        return self.render(
            'admin/paint_inventory_record.html', reference=reference, kind=kind,
            action_label=_PAINT_ACTIONS[kind], current_stock=paint_stock_liters(db.session, reference.id),
            csrf_token=issue_admin_csrf_token(), request_key=secrets.token_urlsafe(32),
        ), status


class PaintWorkSessionAdminView(PaintSpanishViewMixin, BaseView):
    def is_accessible(self):
        return _admin_credentials_valid(request.authorization or {})

    def inaccessible_callback(self, name, **kwargs):
        return Response('Login required', 401, {'WWW-Authenticate': 'Basic realm="Login Required"'})

    @expose('/', methods=['GET', 'POST'])
    def index(self):
        treatment = request.values.get('treatment', 'primer')
        if treatment not in {'primer', 'enamel'}:
            return ('Tratamiento no disponible', 400)
        color = (request.values.get('color') or '').strip()
        corrected_id = request.values.get('corrected_session_id', type=int)
        corrected = db.session.get(PaintWorkSession, corrected_id) if corrected_id else None
        if corrected_id and (corrected is None or corrected.treatment != treatment):
            return ('Sesión de rectificación no disponible', 404)
        if request.method == 'POST':
            if not valid_admin_csrf_token(request.form.get('csrf_token')):
                return ('Token CSRF no válido o caducado', 400)
            request_key = request.form.get('request_key', '')
            try:
                lines = [(int(key[6:]), value) for key, value in request.form.items()
                         if key.startswith('units_') and value.strip() not in {'', '0'}]
                new_consumption = [(int(key[7:]), value) for key, value in request.form.items()
                                   if key.startswith('liters_') and value.strip() not in {'', '0'}]
                previous_ids = [int(value) for value in request.form.getlist('previous_movement_ids')]
                previous_id = request.form.get('previous_movement_id', '').strip()
                if previous_id:
                    previous_ids.append(int(previous_id))
                work = record_paint_work_session(
                    db.session, treatment=treatment, lines=lines,
                    new_consumption=new_consumption, previous_movement_ids=previous_ids,
                    actor=request.authorization.username if request.authorization else 'Taller',
                    note=request.form.get('note', '').strip(), request_key=request_key,
                    corrected_session_id=corrected_id,
                )
                db.session.commit()
            except (ValueError, TypeError, InvalidOperation, IntegrityError) as exc:
                db.session.rollback()
                duplicate = db.session.scalar(db.select(PaintWorkSession).where(PaintWorkSession.request_key == request_key))
                if duplicate is not None:
                    flash(f'La sesión {duplicate.id} ya estaba registrada.', 'info')
                    return redirect(self.get_url('.index'))
                current_app.logger.info('Paint work session rejected: %s', type(exc).__name__)
                flash('No se pudo registrar la sesión. Comprueba unidades, referencias, saldo y movimientos anteriores.', 'error')
                return self._render_form(treatment, color, corrected, status=400)
            flash(f'Sesión de pintura {work.id} registrada.', 'success')
            return redirect(self.get_url('.index'))
        return self._render_form(treatment, color, corrected)

    def _render_form(self, treatment, color, corrected, *, status=200):
        pending = pending_paint_work_lines(db.session)
        progress = paint_progress_for_details(db.session, (detail.id for _, detail, _, _ in pending))
        colors = sorted({str(detail.color or '').strip() for _, detail, _, enamel in pending if enamel > 0 and detail.color})
        if treatment == 'enamel' and corrected is None:
            if color not in colors:
                color = ''
            if not color and len(colors) == 1:
                color = colors[0]
        if corrected is not None:
            original = {line.order_detail_id: line for line in corrected.lines}
            rows = [(line.order_detail.order, line.order_detail,
                     max(0, line.order_detail.quantity - progress.get((line.order_detail_id, 'primer'), 0)),
                     max(0, line.order_detail.quantity - progress.get((line.order_detail_id, 'enamel'), 0)))
                    for line in corrected.lines]
            if treatment == 'enamel':
                color = str(rows[0][1].color or '').strip() if rows else ''
        else:
            original = {}
            rows = [(order, detail, primer, enamel) for order, detail, primer, enamel in pending
                    if (primer if treatment == 'primer' else enamel) > 0
                    and (treatment == 'primer' or not color or str(detail.color or '').strip() == color)]
        order_groups = {}
        color_labels = {}
        for row in rows:
            order, detail, _, _ = row
            group = order_groups.setdefault(order.id, {'order': order, 'rows': [], 'units': 0})
            group['rows'].append(row)
            group['units'] += detail.quantity
            code = str(detail.color or '').strip()
            rule = CONFIGURATOR_COLORS.get(code)
            if rule:
                finish = 'satinado' if code.startswith('satinado_') else 'forja' if code.startswith('forja_') else rule['finish_label'].lower()
                color_labels[detail.id] = f"{rule['name']} {finish}"
            else:
                color_labels[detail.id] = code or 'Color sin asignar'
        references = [reference for reference in db.session.execute(
            db.select(PaintReference).where(PaintReference.is_active.is_(True))
            .order_by(PaintReference.brand_range, PaintReference.color_name)
        ).scalars() if _reference_matches(db.session, reference, treatment, color if treatment == 'enamel' else None)]
        previous = db.session.execute(
            db.select(PaintMovement).outerjoin(PaintWorkSessionMovement,
                PaintWorkSessionMovement.movement_id == PaintMovement.id)
            .where(PaintMovement.movement_type == 'consumption',
                   PaintWorkSessionMovement.id.is_(None),
                   PaintMovement.reference_id.in_([reference.id for reference in references]))
            .order_by(PaintMovement.occurred_at.desc(), PaintMovement.id.desc()).limit(40)
        ).scalars().all() if corrected is None and references else []
        history = db.session.execute(db.select(PaintWorkSession)
            .order_by(PaintWorkSession.id.desc()).limit(20)).scalars().all()
        return self.render('admin/paint_work_sessions.html', treatment=treatment,
            color=color, colors=colors, order_groups=list(order_groups.values()),
            color_labels=color_labels, original=original,
            references=references, previous=previous, history=history,
            corrected=corrected, csrf_token=issue_admin_csrf_token(),
            request_key=secrets.token_urlsafe(32), status=status), status


class PaintAutoIssueAdminView(PaintSpanishViewMixin, BaseView):
    def is_accessible(self):
        return _admin_credentials_valid(request.authorization or {})

    def inaccessible_callback(self, name, **kwargs):
        return Response('Login required', 401, {'WWW-Authenticate': 'Basic realm="Login Required"'})

    @expose('/')
    def index(self):
        issues = db.session.execute(db.select(PaintAutoConsumptionIssue).where(
            PaintAutoConsumptionIssue.resolved_at.is_(None)
        ).order_by(PaintAutoConsumptionIssue.created_at, PaintAutoConsumptionIssue.id)).scalars().all()
        orders = {order.id: order for order in db.session.execute(db.select(Orders).where(
            Orders.id.in_({issue.order_id for issue in issues})
        )).scalars()} if issues else {}
        references = db.session.execute(db.select(PaintReference).where(PaintReference.is_active.is_(True))).scalars().all()
        rows = []
        for issue in issues:
            options = [reference for reference in references if _reference_matches(
                db.session, reference, issue.treatment, issue.color_code if issue.treatment == 'enamel' else None
            )]
            previous = db.session.execute(db.select(PaintMovement).outerjoin(PaintWorkSessionMovement,
                PaintWorkSessionMovement.movement_id == PaintMovement.id).where(
                PaintMovement.reference_id.in_([reference.id for reference in options]),
                PaintMovement.movement_type == 'consumption', PaintWorkSessionMovement.id.is_(None)
            ).order_by(PaintMovement.occurred_at.desc()).limit(30)).scalars().all() if options else []
            rows.append({'issue': issue, 'order': orders[issue.order_id],
                         'references': options, 'previous': previous})
        return self.render('admin/paint_auto_issues.html', rows=rows, csrf_token=issue_admin_csrf_token())

    @expose('/record/<int:order_id>', methods=['POST'])
    def record(self, order_id):
        if not valid_admin_csrf_token(request.form.get('csrf_token')):
            return ('Token CSRF no válido o caducado', 400)
        raw_issue_id = request.form.get('issue_id')
        if raw_issue_id is not None and not raw_issue_id.isdecimal():
            return ('Incidencia no válida', 400)
        issue_id = int(raw_issue_id) if raw_issue_id is not None else None
        issues = db.session.execute(db.select(PaintAutoConsumptionIssue).where(
            PaintAutoConsumptionIssue.order_id == order_id,
            PaintAutoConsumptionIssue.resolved_at.is_(None)
        )).scalars().all()
        if issue_id is not None and not any(issue.id == issue_id for issue in issues):
            return ('Incidencia no disponible', 404)
        overrides = {}
        previous = {}
        for issue in issues:
            if issue_id is not None and issue.id != issue_id:
                continue
            selected = request.form.get(f'reference_{issue.id}', '').strip()
            if selected:
                try:
                    overrides[(issue.treatment, issue.color_code)] = int(selected)
                except ValueError:
                    return ('Referencia de pintura no válida', 400)
            movement_ids = request.form.getlist(f'previous_{issue.id}')
            if movement_ids:
                try:
                    previous[(issue.treatment, issue.color_code)] = [int(value) for value in movement_ids]
                except ValueError:
                    return ('Movimiento de pintura no válido', 400)
        try:
            process_paint_consumption(db.session, order_id, actor=request.authorization.username,
                reference_overrides=overrides, previous_movements=previous,
                ignore_unlinked=request.form.get('ignore_unlinked') == 'yes',
                only_keys={(issue.treatment, issue.color_code) for issue in issues if issue.id == issue_id}
                          if issue_id is not None else None)
            db.session.commit()
        except (ValueError, IntegrityError):
            db.session.rollback()
            flash('No se pudo registrar el consumo pendiente.', 'error')
            return redirect(self.get_url('.index'))
        remaining_count = db.session.scalar(db.select(func.count(PaintAutoConsumptionIssue.id)).where(
            PaintAutoConsumptionIssue.order_id == order_id, PaintAutoConsumptionIssue.resolved_at.is_(None)
        ))
        flash('Consumo registrado.' if not remaining_count else 'Algunos consumos siguen pendientes; revisa las incidencias.',
              'success' if not remaining_count else 'warning')
        return redirect(self.get_url('.index'))


class DeliveryEstimateCacheInvalidationMixin:
    form_base_class = SecureForm

    def _notify_delivery_cache(self):
        if not revalidate_delivery_estimate_cache(current_app.logger):
            flash('Cambios guardados, pero la actualización de la previsión pública está pendiente.', 'warning')

    def create_model(self, form):
        result = super().create_model(form)
        if result:
            self._notify_delivery_cache()
        return result

    def update_model(self, form, model):
        result = super().update_model(form, model)
        if result:
            self._notify_delivery_cache()
        return result

    def delete_model(self, model):
        result = super().delete_model(model)
        if result:
            self._notify_delivery_cache()
        return result


class DeliveryEstimateConfigAdminView(DeliveryEstimateCacheInvalidationMixin, SafeModelView):
    can_delete = False
    edit_template = 'admin/delivery_estimate_edit.html'
    form_columns = ('delivery_days', 'range_days', 'quantity_four_to_five_days',
                    'quantity_six_or_more_days', 'hinged_product_days', 'is_active')
    column_labels = {
        'delivery_days': 'Plazo base (días naturales)',
        'range_days': 'Amplitud del intervalo (días naturales)',
        'quantity_four_to_five_days': 'Suplemento 4–5 rejas (días)',
        'quantity_six_or_more_days': 'Suplemento 6 o más rejas (días)',
        'hinged_product_days': 'Suplemento por abatibles (días)',
        'is_active': 'Configuración activa',
    }
    form_args = {
        field: {'validators': [validators.InputRequired(), validators.NumberRange(min=0, max=365)]}
        for field in ('delivery_days', 'range_days', 'quantity_four_to_five_days',
                      'quantity_six_or_more_days', 'hinged_product_days')
    }

    def on_model_change(self, form, model, is_created):
        if model.is_active and self.session.query(DeliveryEstimateConfig.id).filter(
            DeliveryEstimateConfig.is_active.is_(True), DeliveryEstimateConfig.id != model.id
        ).first():
            raise ValueError('Ya existe una configuración de entrega activa.')
        return super().on_model_change(form, model, is_created)

    @expose('/preview/')
    def preview(self):
        config_id = request.args.get('config_id', type=int)
        config = self.session.get(DeliveryEstimateConfig, config_id) if config_id else None
        if config is None:
            return Response('Configuración no encontrada', 404)
        try:
            quantity = int(request.args.get('quantity', '1'))
            if quantity < 1 or quantity > 100:
                raise ValueError('Indica entre 1 y 100 rejas.')
            hinged = request.args.get('hinged') == '1'
            line = SimpleNamespace(quantity=quantity, product=SimpleNamespace(
                opening_type='hinged' if hinged else 'fixed'))
            estimate, delivery_day = estimate_with_calendar(self.session, config, [line],
                                                            include_adjustments=True)
            error = None
        except (ValueError, DeliveryCalendarUnavailable) as exc:
            estimate = delivery_day = None
            error = str(exc)
            quantity = request.args.get('quantity', '1')
            hinged = request.args.get('hinged') == '1'
        return self.render('admin/delivery_estimate_preview.html', config=config, quantity=quantity,
                           hinged=hinged, estimate=estimate, delivery_day=delivery_day, error=error)


class DeliveryHolidayCalendarAdminView(DeliveryEstimateCacheInvalidationMixin, SafeModelView):
    can_delete = False
    form_columns = ('year', 'boe_url', 'is_complete')
    column_labels = {'year': 'Año', 'boe_url': 'Publicación oficial BOE',
                     'is_complete': 'Calendario revisado y completo'}
    form_args = {'year': {'validators': [validators.InputRequired(), validators.NumberRange(min=2000, max=2100)]}}

    def on_model_change(self, form, model, is_created):
        url = urlsplit(model.boe_url or '')
        if (url.scheme != 'https' or url.hostname not in ('boe.es', 'www.boe.es')
                or not re.search(r'(?:^|&)id=BOE-A-\d{4}-\d+(?:&|$)', url.query)):
            raise ValueError('Indica la URL HTTPS de la resolución oficial BOE-A correspondiente.')
        if model.is_complete and not self.session.query(DeliveryNationalHoliday.id).filter_by(year=model.year).first():
            raise ValueError('Añade los festivos nacionales antes de confirmar el año.')
        return super().on_model_change(form, model, is_created)


class DeliveryNationalHolidayAdminView(DeliveryEstimateCacheInvalidationMixin, SafeModelView):
    form_columns = ('year', 'day', 'name')
    column_labels = {'year': 'Año BOE', 'day': 'Fecha', 'name': 'Festivo nacional común'}

    def on_model_change(self, form, model, is_created):
        calendar = self.session.get(DeliveryHolidayCalendar, model.year)
        if not calendar or calendar.is_complete:
            raise ValueError('Crea un año sin confirmar o desconfírmalo antes de editar sus festivos.')
        if model.day is None or model.day.year != model.year:
            raise ValueError('La fecha debe pertenecer al año indicado.')
        return super().on_model_change(form, model, is_created)

    def on_model_delete(self, model):
        if model.calendar.is_complete:
            raise ValueError('Desconfirma el año antes de retirar un festivo.')
        return super().on_model_delete(model)


class GoogleAdsMonthlySpendAdminView(SafeModelView):
    column_list = ("year", "month", "amount", "note")
    column_labels = {
        "year": "Año",
        "month": "Mes",
        "amount": "Importe (€)",
        "note": "Nota",
    }
    column_default_sort = [("year", True), ("month", True)]
    form_columns = ("year", "month", "amount", "note")
    form_overrides = {
        "year": IntegerField,
        "month": IntegerField,
        "amount": DecimalField,
        "note": TextAreaField,
    }
    form_args = {
        "year": {"validators": [validators.InputRequired(), validators.NumberRange(min=1, max=9999)]},
        "month": {"validators": [validators.InputRequired(), validators.NumberRange(min=1, max=12)]},
        "amount": {"validators": [validators.InputRequired(), validators.NumberRange(min=Decimal("0"))]},
    }


# ========================== VISTAS ==========================
def _format_cart_reminder(view, context, model, name):
    user = getattr(model, 'user', None)
    if not user:
        return Markup('<span class="text-muted">No elegible</span>')

    eligibility = get_cart_reminder_eligibility(db_session=view.session, user=user)
    if not eligibility.eligible or not eligibility.cart_items or eligibility.cart_items[0].id != model.id:
        return Markup('<span class="text-muted">No elegible</span>')

    action_url = view.get_url(".send_cart_reminder", cart_id=model.id)
    confirmation = "Se enviara un recordatorio manual con el carrito guardado. Continuar?"
    return Markup(
        '<form method="post" action="{action_url}" style="margin:0;" '
        'onsubmit="return confirm(\'{confirmation}\');">'
        '<input type="hidden" name="csrf_token" value="{csrf_token}">'
        '<button type="submit" class="btn btn-primary btn-sm">Enviar recordatorio</button>'
        "</form>"
    ).format(action_url=action_url, confirmation=confirmation,
             csrf_token=issue_admin_csrf_token())


class UsersAdminView(SafeModelView):
    fast_mass_delete = False

    def delete_model(self, model):
        from api.user_deletion_service import UserDeletionBlocked, delete_user_without_history

        try:
            delete_user_without_history(model, session=self.session)
        except UserDeletionBlocked as exc:
            flash(str(exc), "error")
            return False
        except Exception:
            current_app.logger.exception("User deletion failed")
            flash("No se pudo eliminar la cuenta.", "error")
            return False
        return True

    column_default_sort = ('id', True)  # DESC
    column_sortable_list = ('id', 'email')
    column_searchable_list = ('email',)
    column_list = (
        'id',
        'email',
        'firstname',
        'lastname',
        'phone',
        'is_active',
        'is_admin',
        'shipping_address',
        'shipping_city',
        'shipping_postal_code',
        'billing_address',
        'billing_city',
        'billing_postal_code',
        'CIF',
    )
    form_excluded_columns = ('password', 'orders', 'favorites', 'cart')

    column_labels = {
        'phone': 'Teléfono',
    }

    column_formatters = {
        'email': lambda v, c, m, p: Markup(f'<a href="mailto:{m.email}">{m.email}</a>') if m.email else '',
    }


class ProductPriceAdminView(BaseView):
    def is_accessible(self):
        return _admin_credentials_valid(request.authorization or {})

    def inaccessible_callback(self, name, **kwargs):
        return Response('Login required', 401, {'WWW-Authenticate': 'Basic realm="Login Required"'})

    @expose('/', methods=['GET', 'POST'])
    def index(self):
        token = issue_admin_csrf_token()
        if request.method == 'POST':
            supplied = request.headers.get('X-CSRF-Token')
            if not valid_admin_csrf_token(supplied):
                return jsonify({'error': 'Formulario caducado. Recarga la página.'}), 400
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify({'error': 'La solicitud de precios no es válida.'}), 400
            try:
                count = save_regular_prices(db.session, payload.get('changes'))
            except ProductPriceConflict as exc:
                db.session.rollback()
                return jsonify({'error': str(exc)}), 409
            except ProductPriceError as exc:
                db.session.rollback()
                return jsonify({'error': str(exc)}), 400
            except Exception:
                db.session.rollback()
                current_app.logger.exception('product_price_batch_save_failed')
                return jsonify({'error': 'No se pudieron guardar las tarifas.'}), 500
            revalidated = revalidate_product_prices_cache(current_app.logger)
            return jsonify({'saved': count, 'cache_revalidated': revalidated})

        def selected_filter(name):
            raw = request.args.get(name, '')
            if not raw:
                return None
            try:
                value = int(raw)
            except ValueError:
                return None
            return value if value > 0 else None

        category_id = selected_filter('category_id')
        subcategory_id = selected_filter('subcategory_id')
        published = request.args.get('published', '')
        products_query = db.select(Products).options(
            selectinload(Products.categoria), selectinload(Products.subcategoria)
        )
        if category_id:
            products_query = products_query.where(Products.categoria_id == category_id)
        if subcategory_id:
            products_query = products_query.where(Products.subcategoria_id == subcategory_id)
        if published in {'0', '1'}:
            products_query = products_query.where(Products.published.is_(published == '1'))
        products = db.session.execute(products_query.order_by(
            Products.sort_order.asc(), Products.nombre.asc(), Products.id.asc()
        )).scalars().all()
        return self.render(
            'admin/product_prices.html', products=products,
            categories=db.session.execute(db.select(Categories).order_by(Categories.nombre)).scalars().all(),
            subcategories=db.session.execute(db.select(Subcategories).order_by(Subcategories.nombre)).scalars().all(),
            category_id=category_id, subcategory_id=subcategory_id, published=published,
            csrf_token=token,
        )


class ProductAdminView(SafeModelView):
    extra_js = ('/static/js/admin_product_discount.js',)
    form_widget_args = {'porcentaje_rebaja': {'readonly': True}}
    column_sortable_list = ('id', 'sort_order', 'nombre', 'precio', 'precio_rebajado', 'categoria_id')  # 👈 AÑADIDO
    column_extra_row_actions = [
        EndpointLinkRowAction('glyphicon glyphicon-sort', '.order_images',
                              title='Ordenar imágenes', id_arg='product_id'),
    ]

    @expose('/order-images/<int:product_id>', methods=['GET', 'POST'])
    def order_images(self, product_id):
        product = Products.query.get_or_404(product_id)
        if request.method == 'POST':
            supplied = request.form.get('csrf_token')
            if not valid_admin_csrf_token(supplied):
                return Response('Invalid CSRF token', 400)
            try:
                save_product_image_order(db.session, product_id, request.form.getlist('image_order'))
            except ProductImageOrderError as exc:
                db.session.rollback()
                flash(str(exc), 'error')
            except Exception:
                db.session.rollback()
                current_app.logger.exception('Product image ordering failed for product_id=%s', product_id)
                flash('No se pudo guardar el orden de las imágenes.', 'error')
            else:
                flash('Orden de imágenes guardado.', 'success')
            return redirect(self.get_url('.order_images', product_id=product_id))

        csrf_token = issue_admin_csrf_token()
        return self.render(
            'admin/product_image_order.html', product=product,
            images=image_order_entries(product), csrf_token=csrf_token,
            edit_url=self.get_url('.edit_view', id=product_id),
        )


    column_searchable_list = ('nombre',)
    column_filters = ('categoria_id', 'published', 'available_for_sale')
    column_labels = {
        'published': 'Publicado',
        'available_for_sale': 'Disponible para venta',
        'opening_type': 'Tipo de apertura',
    }
    form_args = {
        'published': {
            'label': 'Publicado',
            'description': 'Determina si la ficha pública existe y puede aparecer en el sitemap.',
            'default': True,
        },
        'available_for_sale': {
            'label': 'Disponible para venta',
            'description': 'Determina si puede aparecer en catálogos y aceptar nuevos pedidos.',
            'default': True,
        },
        'porcentaje_rebaja': {
            'label': 'Porcentaje Rebaja',
            'description': 'Calculado automáticamente a partir de los precios y redondeado hacia abajo.',
        },
    }
    page_size = 50
    can_set_page_size = True

    form_columns = [
        'nombre',
        'slug',
        'sort_order',        
        'categoria_id',
        'subcategoria',
        'descripcion',
        'descripcion_seo',
        'titulo_seo',
        'h1_seo',
        'precio',
        'precio_rebajado',
        'porcentaje_rebaja',
        'opening_type',
        'has_abatible',
        'has_door_model',
        'es_mas_vendido',
        'es_nuevo_diseno',
        'published',
        'available_for_sale',
        'imagen'
    ]

    PRIORITY_CATEGORY_NAMES = ['rejas', 'rejas para ventanas']

    def _priority_category_ids(self):
        q = Categories.query.with_entities(Categories.id, Categories.nombre)
        ids = []
        for cid, nombre in q:
            nom = (nombre or '').lower()
            if any(token in nom for token in self.PRIORITY_CATEGORY_NAMES):
                ids.append(cid)
        return ids

    def get_query(self):
        """
        Orden final:
        1. sort_order ASC (orden manual)
        2. prioridad categorías
        3. categoria_id ASC
        4. nombre ASC
        5. id ASC
        """
        from sqlalchemy import case
        ids = self._priority_category_ids() or [-1]
        priority = case((Products.categoria_id.in_(ids), 0), else_=1)

        return (
            super().get_query()
            .order_by(
                Products.sort_order.asc(),   
                priority.asc(),
                Products.categoria_id.asc(),
                Products.nombre.asc(),
                Products.id.asc()
            )
        )

    def get_count_query(self):
        return super().get_count_query()

    form_extra_fields = {
        'categoria_id': SelectField('Categoría', choices=[]),
        'opening_type': SelectField(
            'Tipo de apertura',
            choices=[
                ('fixed', 'Fija'),
                ('hinged', 'Abatible'),
            ],
        ),
    }

    def on_form_prefill(self, form, id):
        form.categoria_id.choices = [(c.id, c.nombre) for c in Categories.query.all()]

    def create_form(self, obj=None):
        form = super().create_form(obj)
        form.categoria_id.choices = [(c.id, c.nombre) for c in Categories.query.all()]
        return form

    def edit_form(self, obj=None):
        form = super().edit_form(obj)
        form.categoria_id.choices = [(c.id, c.nombre) for c in Categories.query.all()]
        return form

    def validate_form(self, form):
        if not super().validate_form(form):
            return False
        try:
            calculate_discount_percentage(form.precio.data, form.precio_rebajado.data)
        except ValueError as exc:
            form.precio_rebajado.errors.append(str(exc))
            return False
        return True

    def on_model_change(self, form, model, is_created):
        model.porcentaje_rebaja = calculate_discount_percentage(model.precio, model.precio_rebajado)
        if not model.published and model.available_for_sale:
            model.available_for_sale = False
            flash(
                'Al despublicar el producto también se ha desactivado su disponibilidad para venta.',
                'warning',
            )

        return super().on_model_change(form, model, is_created)

    def _notify_price_cache(self):
        if not revalidate_product_prices_cache(current_app.logger):
            flash('Cambios guardados, pero la actualización del precio público está pendiente.', 'warning')

    def create_model(self, form):
        result = super().create_model(form)
        if result:
            self._notify_price_cache()
        return result

    def update_model(self, form, model):
        result = super().update_model(form, model)
        if result:
            self._notify_price_cache()
        return result

    def handle_view_exception(self, exc):
        if isinstance(exc, IntegrityError) and (
            'ck_products_published_available_for_sale'
            in str(getattr(exc, 'orig', ''))
        ):
            current_app.logger.warning(
                'Product lifecycle constraint rejected an administrative update.',
                exc_info=True,
            )
            flash(
                'Un producto no publicado no puede estar disponible para la venta.',
                'error',
            )
            return True

        return super().handle_view_exception(exc)

    column_formatters = {
        'descripcion': lambda v, c, m, p: (m.descripcion[:30] + '…') if m.descripcion and len(m.descripcion) > 30 else (m.descripcion or ''),
        'descripcion_seo': lambda v, c, m, p: (m.descripcion_seo[:30] + '…') if m.descripcion_seo and len(m.descripcion_seo) > 30 else (m.descripcion_seo or ''),
        'titulo_seo': lambda v, c, m, p: (m.titulo_seo[:30] + '…') if m.titulo_seo and len(m.titulo_seo) > 30 else (m.titulo_seo or ''),
        'h1_seo': lambda v, c, m, p: (m.h1_seo[:30] + '…') if m.h1_seo and len(m.h1_seo) > 30 else (m.h1_seo or ''),
    }


def _find_order_ordinary_invoice(view, order):
    return (
        view.session.query(Invoices)
        .filter(
            Invoices.order_id == order.id,
            Invoices.invoice_type == ORDINARY_INVOICE_TYPE,
        )
        .order_by(Invoices.id.asc())
        .first()
    )


def _format_order_invoice_detail(view, context, model, name):
    invoice = _find_order_ordinary_invoice(view, model)
    if invoice:
        return Markup("<span>Factura emitida: {}</span>").format(invoice.invoice_number)

    legacy_invoice_number = getattr(model, name, None)
    legacy_notice = (
        Markup('<div class="text-muted">Número legacy en pedido: {}</div>').format(legacy_invoice_number)
        if legacy_invoice_number
        else Markup('<div class="text-muted">Sin factura fiscal emitida.</div>')
    )
    action_url = view.get_url(".issue_invoice", order_id=model.id)
    confirmation = "Se asignará un número fiscal y la factura emitida será inmutable. ¿Continuar?"

    return Markup(
        '<div class="order-invoice-admin-action">'
        "{legacy_notice}"
        '<form method="post" action="{action_url}" style="margin-top: 8px;" '
        'onsubmit="return confirm(\'{confirmation}\');">'
        '<input type="hidden" name="csrf_token" value="{csrf_token}">'
        '<button type="submit" class="btn btn-success btn-sm">Emitir factura</button>'
        "</form>"
        "</div>"
    ).format(
        legacy_notice=legacy_notice,
        action_url=action_url,
        confirmation=confirmation,
        csrf_token=issue_admin_csrf_token(),
    )


def _admin_issue_invoice_success_message(result):
    if result.created:
        return f"Factura {result.invoice_number} emitida correctamente."
    return f"El pedido ya tenía emitida la factura {result.invoice_number}."


class DesignServiceConfigAdminView(SafeModelView):
    can_create = False
    can_delete = False
    can_view_details = True
    form_columns = ("is_active", "base_price_gross", "currency", "lead_time_hours")
    column_list = ("is_active", "base_price_gross", "currency", "lead_time_hours", "updated_at")
    column_labels = {
        "is_active": "Servicio activo",
        "base_price_gross": "Precio base por diseño (IVA incluido)",
        "currency": "Moneda",
        "lead_time_hours": "Plazo orientativo (horas)",
        "updated_at": "Actualizado",
    }
    form_widget_args = {
        "currency": {"readonly": True},
    }

    def on_model_change(self, form, model, is_created):
        if model.id not in (None, 1):
            raise ValueError("Solo puede existir una configuración de diseño previo.")
        model.id = 1
        model.currency = "EUR"
        return super().on_model_change(form, model, is_created)


class DesignServicePriceTierAdminView(SafeModelView):
    column_list = ("min_design_count", "unit_price_gross")
    form_columns = ("min_design_count", "unit_price_gross")
    column_labels = {
        "min_design_count": "Desde diseños",
        "unit_price_gross": "Precio por diseño (IVA incluido)",
    }

    def on_model_change(self, form, model, is_created):
        model.config_id = 1
        config = db.session.get(DesignServiceConfig, 1)
        if config and model.unit_price_gross is not None and model.unit_price_gross > config.base_price_gross:
            raise ValueError("Un tramo no puede superar el precio base por diseño.")
        return super().on_model_change(form, model, is_created)


DESIGN_RESULT_UPLOAD_SUBMISSION_TOKEN_SESSION_KEY = "design_result_upload_submission"


def _issue_design_result_upload_csrf_token():
    return issue_admin_csrf_token()


def _valid_design_result_upload_csrf_token(token):
    return valid_admin_csrf_token(token)


def _issue_design_result_upload_submission_token():
    token = secrets.token_urlsafe(32)
    session[DESIGN_RESULT_UPLOAD_SUBMISSION_TOKEN_SESSION_KEY] = token
    return token


def _consume_design_result_upload_submission_token(token):
    expected_token = session.get(DESIGN_RESULT_UPLOAD_SUBMISSION_TOKEN_SESSION_KEY)
    if not (
        expected_token
        and token
        and hmac.compare_digest(str(expected_token), str(token))
    ):
        return False
    session.pop(DESIGN_RESULT_UPLOAD_SUBMISSION_TOKEN_SESSION_KEY, None)
    return True


def _format_design_request_result(view, context, model, name):
    metadata_state = result_metadata_state(model)
    if metadata_state == "partial":
        return Markup(
            "<span class='text-danger'>AVISO: metadatos de resultado incompletos. Requiere revisión.</span>"
        )

    if model.status == DesignRequest.STATUS_DELIVERED and metadata_state != "complete" and not has_complete_delivery(model):
        return Markup(
            "<span class='text-danger'>AVISO: solicitud entregada sin resultado privado válido.</span>"
        )

    if model.status in {DesignRequest.STATUS_IN_PROGRESS, DesignRequest.STATUS_DELIVERED}:
        upload_url = view.get_url(".manage_deliverables", design_request_id=model.id)
        return Markup(
            '<a class="btn btn-primary btn-sm" href="{upload_url}">GESTIONAR ENTREGA</a>'
        ).format(upload_url=escape(upload_url))

    if metadata_state == "complete":
        return Markup("<span class='text-success'>Resultado privado: {filename}</span>").format(
            filename=escape(model.result_filename)
        )

    return "—"


class DesignRequestAdminView(SafeModelView):
    can_create = False
    can_delete = False
    can_view_details = True
    column_list = (
        "reference",
        "status",
        "user",
        "items",
        "result_filename",
        "price_gross",
        "currency",
        "requested_at",
        "paid_at",
    )
    column_details_list = (
        *column_list,
        "lead_time_hours",
        "started_at",
        "delivered_at",
        "cancelled_at",
        "order_id",
        "result_mime",
        "result_size",
        "result_sha256",
    )
    column_filters = ("status", "requested_at", "paid_at")
    column_searchable_list = ("reference",)
    column_default_sort = ("requested_at", True)
    form_columns = ("status",)
    form_extra_fields = {
        "status": SelectField(
            "Estado",
            choices=[
                (DesignRequest.STATUS_PENDING_PAYMENT, "Pendiente de pago"),
                (DesignRequest.STATUS_PENDING, "Pendiente"),
                (DesignRequest.STATUS_IN_PROGRESS, "En curso"),
                (DesignRequest.STATUS_DELIVERED, "Entregado"),
            ],
        ),
    }
    column_labels = {
        "reference": "Referencia",
        "status": "Estado",
        "user": "Cliente",
        "items": "Diseños",
        "price_gross": "Precio bruto",
        "currency": "Moneda",
        "requested_at": "Solicitada",
        "paid_at": "Pagada",
        "started_at": "Iniciada",
        "delivered_at": "Entregada",
        "cancelled_at": "Cancelada",
        "lead_time_hours": "Plazo orientativo (horas)",
        "order_id": "Pedido",
        "result_filename": "Resultado",
        "result_mime": "Tipo de resultado",
        "result_size": "Tamaño",
        "result_sha256": "Hash SHA-256",
    }
    column_formatters = {
        "result_filename": _format_design_request_result,
    }
    column_formatters_detail = column_formatters

    _ALLOWED_TRANSITIONS = {
        DesignRequest.STATUS_PENDING_PAYMENT: set(),
        DesignRequest.STATUS_PENDING: {DesignRequest.STATUS_IN_PROGRESS},
        DesignRequest.STATUS_IN_PROGRESS: {DesignRequest.STATUS_DELIVERED},
        DesignRequest.STATUS_DELIVERED: set(),
        DesignRequest.STATUS_CANCELLED: set(),
    }

    def on_model_change(self, form, model, is_created):
        if is_created:
            raise ValueError("Las solicitudes de diseño se crean desde el flujo de compra.")

        history = inspect(model).attrs.status.history
        previous_status = history.deleted[0] if history.deleted else model.status
        new_status = form.status.data
        if previous_status != new_status:
            if new_status == DesignRequest.STATUS_DELIVERED:
                raise ValueError(
                    "La entrega se cierra exclusivamente desde SUBIR RESULTADO."
                )
            try:
                model.status = previous_status
                transition_design_request_status(design_request=model, new_status=new_status)
            except DesignServiceValidationError as exc:
                raise ValueError(str(exc)) from exc
        return super().on_model_change(form, model, is_created)

    @expose("/<int:design_request_id>/entregables/", methods=["GET", "POST"])
    def manage_deliverables(self, design_request_id):
        design_request = self.session.get(DesignRequest, design_request_id)
        if design_request is None:
            flash("Solicitud de diseño no encontrada.", "error")
            return redirect(self.get_url(".index_view"))
        detail_url = self.get_url(".details_view", id=design_request.id)
        if design_request.status not in {DesignRequest.STATUS_IN_PROGRESS, DesignRequest.STATUS_DELIVERED}:
            flash("La solicitud debe estar en curso o entregada.", "error")
            return redirect(detail_url)
        if request.method == "GET":
            return self.render(
                "admin/design_request_deliverables.html",
                design_request=design_request,
                csrf_token=_issue_design_result_upload_csrf_token(),
                submission_token=_issue_design_result_upload_submission_token(),
                action_url=self.get_url(".manage_deliverables", design_request_id=design_request.id),
                cancel_url=detail_url,
            )
        if not _valid_design_result_upload_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(request.url)
        if not _consume_design_result_upload_submission_token(request.form.get("submission_token")):
            flash("Esta entrega ya se ha procesado o el formulario ha caducado.", "error")
            return redirect(detail_url)
        additions = []
        for item in design_request.items:
            for kind, field in (("glb", "glb"), ("image", "images"), ("pdf", "pdfs")):
                additions.extend(
                    (item.id, kind, file) for file in request.files.getlist(f"{field}_{item.id}")
                    if file and file.filename
                )
        try:
            retire_ids = [int(value) for value in request.form.getlist("retire_ids")]
        except ValueError:
            flash("La selección de archivos para retirar no es válida.", "error")
            return redirect(request.url)
        result = None
        storage = None
        try:
            storage = get_private_object_storage(current_app)
            result = apply_delivery_changes(
                db_session=self.session, request_id=design_request.id,
                additions=additions, retire_ids=retire_ids,
                message=request.form.get("customer_message", ""),
                deliver=True, storage=storage,
            )
            if not result.changed and design_request.status == DesignRequest.STATUS_DELIVERED:
                raise DesignDeliveryError("No hay cambios que entregar.")
            self.session.commit()
        except (DesignDeliveryError, PrivateObjectStorageConfigurationError, PrivateObjectStorageOperationError) as exc:
            self.session.rollback()
            flash(str(exc), "error")
            return redirect(request.url)
        except Exception:
            self.session.rollback()
            if result and storage:
                for key in result.uploaded_keys:
                    try:
                        storage.delete_object(storage_key=key)
                    except Exception:
                        current_app.logger.exception("Could not compensate design deliverable upload")
            current_app.logger.exception("Design deliverable update failed request_id=%s", design_request.id)
            flash("No se ha podido guardar la entrega.", "error")
            return redirect(request.url)
        if request.form.get("notify") == "yes":
            sent = send_design_result_ready_email(
                design_request=result.design_request,
                frontend_url=current_app.config.get("FRONTEND_URL"),
                mail_username=current_app.config.get("MAIL_USERNAME"),
                logger=current_app.logger,
            )
            if not sent:
                flash("Entrega guardada, pero el correo no se ha enviado. Contacta al cliente.", "warning")
        flash("Entregables privados guardados y accesibles desde Mi Cuenta.", "success")
        return redirect(detail_url)

    @expose("/<int:design_request_id>/subir-resultado/", methods=["GET", "POST"])
    def upload_result(self, design_request_id):
        design_request = self.session.get(DesignRequest, design_request_id)
        if design_request is None:
            flash("Solicitud de diseño no encontrada.", "error")
            return redirect(self.get_url(".index_view"))

        redirect_url = self.get_url(".details_view", id=design_request.id)
        if request.method == "GET":
            if (
                design_request.status != DesignRequest.STATUS_IN_PROGRESS
                or result_metadata_state(design_request) != "empty"
            ):
                flash(
                    "Solo se puede subir el resultado de una solicitud en curso sin resultado previo.",
                    "error",
                )
                return redirect(redirect_url)
            return self.render(
                "admin/design_request_result_upload.html",
                design_request=design_request,
                csrf_token=_issue_design_result_upload_csrf_token(),
                submission_token=_issue_design_result_upload_submission_token(),
                action_url=self.get_url(
                    ".upload_result",
                    design_request_id=design_request.id,
                ),
                cancel_url=redirect_url,
            )

        if not _valid_design_result_upload_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(request.url)
        if not _consume_design_result_upload_submission_token(
            request.form.get("submission_token")
        ):
            flash("Esta subida ya se ha procesado o el formulario ha caducado.", "error")
            return redirect(redirect_url)

        result = None
        try:
            result = upload_design_result(
                design_request_id=design_request.id,
                file_storage=request.files.get("result"),
                db_session=self.session,
            )
            self.session.commit()
        except DesignResultPersistenceError:
            self.session.rollback()
            current_app.logger.warning(
                "Design result metadata persistence failed design_request_id=%s",
                design_request_id,
            )
            flash("No se ha podido guardar la referencia del resultado privado.", "error")
            return redirect(redirect_url)
        except DesignResultError as error:
            self.session.rollback()
            flash(str(error), "error")
            return redirect(redirect_url)
        except PrivateObjectStorageConfigurationError:
            self.session.rollback()
            current_app.logger.warning("Private design-result storage configuration is missing")
            flash("El almacenamiento privado de resultados no está configurado.", "error")
            return redirect(redirect_url)
        except PrivateObjectStorageOperationError:
            self.session.rollback()
            current_app.logger.warning(
                "Private design-result upload failed design_request_id=%s",
                design_request_id,
            )
            flash("No se ha podido subir el resultado privado.", "error")
            return redirect(redirect_url)
        except Exception:
            self.session.rollback()
            compensate_design_result_upload(result, logger=current_app.logger)
            current_app.logger.exception(
                "Unexpected design-result upload failure design_request_id=%s",
                design_request_id,
            )
            flash("No se ha podido subir el resultado privado.", "error")
            return redirect(redirect_url)

        send_design_result_ready_email(
            design_request=result.design_request,
            frontend_url=current_app.config.get("FRONTEND_URL"),
            mail_username=current_app.config.get("MAIL_USERNAME"),
            logger=current_app.logger,
        )
        flash("Resultado privado subido y solicitud marcada como entregada.", "success")
        return redirect(redirect_url)


def _issue_work_order_csrf_token():
    return issue_admin_csrf_token()


def _valid_work_order_csrf_token(token):
    return valid_admin_csrf_token(token)


_PRODUCTION_QUEUE_STATUSES = frozenset({"pendiente", "fabricacion", "pintura", "embalaje"})
_PAINT_FORECAST_STATUSES = frozenset({"pendiente", "fabricacion", "pintura"})
_PRODUCTION_QUEUE_STATUS_LABELS = {
    "pendiente": "Recibido",
    "fabricacion": "En fabricación",
    "pintura": "En pintura",
    "embalaje": "En embalaje",
}

# Match the established swatches in the Next.js configurator; unknown historical codes get text only.
_PRODUCTION_QUEUE_COLOR_SWATCHES = {
    "satinado_blanco": "#ffffff",
    "satinado_negro": "#000000",
    "satinado_gris": "#494949",
    "satinado_verde": "#183022",
    "forja_negro": "#1a1a1a",
    "forja_gris": "#7a7d80",
    "forja_marron": "#5a3a2a",
    "forja_azul": "#2e4579",
    "forja_verde": "#506c39",
    "forja_dorado": "#947d30",
}


def _paint_production_dashboard(db_session):
    """Forecast physical units by commercial color, independently of work-order progress."""
    consumption = db_session.get(PaintConsumptionConfig, 1)
    enamel_rate = consumption.enamel_liters_per_unit if consumption else DEFAULT_LITERS_PER_UNIT
    primer_rate = consumption.primer_liters_per_unit if consumption else DEFAULT_LITERS_PER_UNIT
    orders = db_session.execute(
        db.select(Orders)
        .where(
            Orders.order_status.in_(_PAINT_FORECAST_STATUSES),
            or_(
                Orders.confirmed_order_context.has(
                    ConfirmedOrderContext.payment_status == "confirmed"
                ),
                and_(
                    ~Orders.confirmed_order_context.has(),
                    Orders.checkout_session.has(
                        CheckoutSessions.status.in_(FINAL_CHECKOUT_STATUSES)
                    ),
                ),
            ),
            Orders.order_details.any(OrderDetails.line_type == "physical"),
        )
        .options(
            selectinload(Orders.order_details).selectinload(OrderDetails.product),
            selectinload(Orders.confirmed_order_context),
            selectinload(Orders.checkout_session),
        )
        .order_by(Orders.order_date.asc(), Orders.id.asc())
    ).scalars().all()
    progress = paint_progress_for_details(
        db_session, (detail.id for order in orders for detail in order.order_details if detail.line_type == "physical")
    )

    groups = {}
    primer_pending_total = 0
    for order in orders:
        quote_snapshot = get_order_quote_snapshot(order)
        for detail in order.order_details:
            if detail.line_type != "physical":
                continue
            configuration = _pending_manufacturing_configuration(quote_snapshot, detail)
            if not configuration["quantity"]:
                continue
            primer_pending = max(0, configuration["quantity"] - progress.get((detail.id, "primer"), 0))
            enamel_pending = max(0, configuration["quantity"] - progress.get((detail.id, "enamel"), 0))
            primer_pending_total += primer_pending
            code = str(detail.color or "").strip()
            group = groups.setdefault(code, {
                "code": code, "label": configuration["color_label"],
                "swatch": configuration["color_swatch"],
                "units": 0, "pending_units": 0, "details": [], "orders": {}, "references": [],
                "link_url": url_for("paintcolorlink.create_view"),
            })
            group["units"] += configuration["quantity"]
            group["pending_units"] += enamel_pending
            line = {
                "locator": order.locator or f"Pedido {order.id}",
                "model": configuration["model_name"],
                "height": configuration["height"],
                "width": configuration["width"],
                "quantity": configuration["quantity"],
                "primer_pending": primer_pending, "enamel_pending": enamel_pending,
                "order_url": url_for("orders.work_order_view", order_id=order.id),
            }
            group["details"].append(line)
            order_group = group["orders"].setdefault(order.id, {
                "id": order.id, "locator": line["locator"], "order_url": line["order_url"],
                "delivery_date": order.estimated_delivery_at,
                "units": 0, "lines": [],
            })
            order_group["units"] += line["quantity"]
            order_group["lines"].append(line)

    references = db_session.execute(
        db.select(PaintReference)
        .where(PaintReference.is_active.is_(True))
        .options(selectinload(PaintReference.color_links))
        .order_by(PaintReference.brand_range, PaintReference.color_name, PaintReference.id)
    ).scalars().all()
    balances = paint_stocks_liters(db_session, (reference.id for reference in references))
    alerts = []
    inventory = []
    primer_references = []
    for reference in references:
        stock = balances.get(reference.id, Decimal("0.000"))
        minimum = reference.minimum_stock_liters
        status = "Agotado" if stock <= 0 else "Stock bajo" if stock <= minimum else "Disponible"
        item = {
            "id": reference.id, "name": str(reference),
            "display_name": f"{reference.brand_range} · {reference.color_name}",
            "brand_range": reference.brand_range, "color_name": reference.color_name,
            "finish": reference.finish, "stock": stock,
            "package_liters": reference.purchase_format_liters,
            "minimum": minimum, "status": status,
            "history_url": url_for("paintinventory.history", reference_id=reference.id),
            "purchase_url": url_for("paintinventory.record", reference_id=reference.id, kind="purchase"),
            "consumption_url": url_for("paintinventory.record", reference_id=reference.id, kind="consumption"),
        }
        inventory.append(item)
        if status != "Disponible":
            alerts.append(item)
        category = paint_category(reference.category)
        if category == "imprimacion":
            primer_references.append(item)
        for link in reference.color_links:
            if category == "esmalte" and link.commercial_color_code in groups:
                groups[link.commercial_color_code]["references"].append(item)

    colors = sorted(groups.values(), key=lambda group: (-group["units"], group["label"]))
    for group in colors:
        group["needed"] = (Decimal(group["pending_units"]) * enamel_rate).quantize(Decimal("0.001"))
        group["references"] = [dict(reference, forecast=forecast_paint(
            group["pending_units"], enamel_rate, reference["stock"], reference["package_liters"]
        )) for reference in group["references"]]
        group["orders"] = sorted(group["orders"].values(), key=lambda order: (
            order["delivery_date"] is None, order["delivery_date"] or date.max, order["id"]
        ))
    unlinked = sum(not group["references"] for group in colors)
    total_units = sum(group["units"] for group in colors)
    return {
        "colors": colors, "units": total_units,
        "enamel_rate": enamel_rate, "primer_rate": primer_rate,
        "primer": {
            "needed": (Decimal(primer_pending_total) * primer_rate).quantize(Decimal("0.001")),
            "pending_units": primer_pending_total,
            "references": [dict(reference, forecast=forecast_paint(
                primer_pending_total, primer_rate, reference["stock"], reference["package_liters"]
            )) for reference in primer_references],
        },
        "consumption_config_url": url_for("paintconsumptionconfig.edit_view", id=1),
        "work_sessions_url": url_for("paintwork.index") if 'paintwork.index' in current_app.view_functions else None,
        "alerts": alerts, "inventory": inventory, "unlinked": unlinked,
        "stock_alert_count": len(alerts),
        "alert_count": len(alerts) + unlinked,
        "inventory_url": url_for("paintinventory.index"),
    }


def _pending_manufacturing_queue(db_session):
    """Return paid physical orders without creating manufacturing work orders."""
    orders = db_session.execute(
        db.select(Orders)
        .outerjoin(WorkOrder, WorkOrder.order_id == Orders.id)
        .where(
            Orders.order_status.in_(_PRODUCTION_QUEUE_STATUSES),
            or_(
                Orders.confirmed_order_context.has(
                    ConfirmedOrderContext.payment_status == "confirmed"
                ),
                and_(
                    ~Orders.confirmed_order_context.has(),
                    Orders.checkout_session.has(
                        CheckoutSessions.status.in_(FINAL_CHECKOUT_STATUSES)
                    ),
                ),
            ),
            Orders.order_details.any(OrderDetails.line_type == "physical"),
            ~Orders.order_details.any(OrderDetails.line_type != "physical"),
            or_(WorkOrder.id.is_(None), WorkOrder.manufactured_at.is_(None)),
        )
        .options(
            selectinload(Orders.order_details).selectinload(OrderDetails.product),
            selectinload(Orders.confirmed_order_context),
            selectinload(Orders.checkout_session),
        )
        .order_by(Orders.order_date.asc(), Orders.id.asc())
    ).scalars().all()
    return tuple(_pending_manufacturing_item(order) for order in orders)


def _pending_manufacturing_item(order, *, today=None):
    details = tuple(order.order_details or ())
    customer_snapshot = get_order_customer_snapshot(order)
    quote_snapshot = get_order_quote_snapshot(order)
    destination_city = _pending_manufacturing_destination_city(details, customer_snapshot)
    customer_name = " ".join(
        part
        for part in (
            str(customer_snapshot.get("firstname") or "").strip(),
            str(customer_snapshot.get("lastname") or "").strip(),
        )
        if part
    )
    if not customer_name and details:
        customer_name = " ".join(
            part
            for part in (
                str(getattr(details[0], "firstname", "") or "").strip(),
                str(getattr(details[0], "lastname", "") or "").strip(),
            )
            if part
        )

    configurations = tuple(
        _pending_manufacturing_configuration(quote_snapshot, detail)
        for detail in details
    )
    total_units = sum(configuration["quantity"] for configuration in configurations)
    if len(details) == 1:
        configuration = configurations[0]
        summary = "{units} ud. · {height} × {width} cm".format(
            units=total_units or "No consta",
            height=configuration["height"],
            width=configuration["width"],
        )
    else:
        summary = f"{len(details)} configuraciones · {total_units} unidades"

    return {
        "locator": order.locator or f"Pedido {order.id}",
        "status_code": order.order_status if order.order_status in _PRODUCTION_QUEUE_STATUS_LABELS else "unknown",
        "status_label": _PRODUCTION_QUEUE_STATUS_LABELS.get(order.order_status, "Estado no disponible"),
        "customer_name": customer_name or "Cliente no identificado",
        "destination_city": destination_city,
        "summary": summary,
        "configurations": configurations,
        "forecast_date": _queue_forecast_date(getattr(order, "estimated_delivery_at", None)),
        "delivery_countdown": _queue_delivery_countdown(
            getattr(order, "estimated_delivery_at", None),
            today=today,
        ),
        "work_order_url": url_for("orders.work_order_view", order_id=order.id),
    }


def _pending_manufacturing_destination_city(details, customer_snapshot):
    first_detail = details[0] if details else None
    if first_detail is not None:
        shipping_fields = ("shipping_address", "shipping_postal_code", "shipping_city")
        if any(str(getattr(first_detail, field, None) or "").strip() for field in shipping_fields):
            return str(getattr(first_detail, "shipping_city", None) or "").strip() or None
    return str(customer_snapshot.get("shipping_city") or "").strip() or None


def _pending_manufacturing_configuration(quote_snapshot, detail):
    quantity = _queue_quantity(getattr(detail, "quantity", None))
    color_code = str(getattr(detail, "color", None) or "").strip()
    color_rule = CONFIGURATOR_COLORS.get(color_code)
    return {
        "model_name": _queue_product_name(quote_snapshot, detail),
        "quantity": quantity,
        "quantity_label": f"{quantity} {'ud.' if quantity == 1 else 'uds.'}",
        "color_label": color_rule["label"] if color_rule else color_code or "Color no consta",
        "color_swatch": _PRODUCTION_QUEUE_COLOR_SWATCHES.get(color_code) if color_rule else None,
        "color_forja": bool(color_rule and color_code.startswith("forja_")),
        "height": _queue_dimension(getattr(detail, "alto", None)),
        "width": _queue_dimension(getattr(detail, "ancho", None)),
    }


def _queue_product_name(quote_snapshot, detail):
    quote_lines = quote_snapshot.get("lines") if isinstance(quote_snapshot, Mapping) else None
    product_id = getattr(detail, "product_id", None)
    if isinstance(quote_lines, list):
        for quote_line in quote_lines:
            if not isinstance(quote_line, Mapping):
                continue
            quoted_product_id = quote_line.get("product_id", quote_line.get("producto_id"))
            if str(quoted_product_id) != str(product_id):
                continue
            product_name = str(quote_line.get("product_name") or "").strip()
            if product_name:
                return product_name

    product = getattr(detail, "product", None)
    product_name = str(getattr(product, "nombre", "") or "").strip()
    if product_name:
        return product_name
    return f"Producto #{product_id}" if product_id is not None else "Producto no identificado"


def _queue_quantity(value):
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _queue_dimension(value):
    if value is None:
        return "No consta"
    return f"{value:g}" if isinstance(value, (float, int)) else str(value)


def _queue_forecast_date(value):
    if not isinstance(value, date):
        return "No consta"
    weekdays = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    return f"{value:%d/%m/%Y} · {weekdays[value.weekday()]}"


def _queue_delivery_countdown(estimated_delivery_at, *, today=None):
    if not estimated_delivery_at:
        return None

    current_date = today or date.today()
    days_remaining = (estimated_delivery_at - current_date).days
    if days_remaining > 1:
        return f"Faltan {days_remaining} días"
    if days_remaining == 1:
        return "Falta 1 día"
    if days_remaining == 0:
        return "Entrega hoy"
    return f"Retraso: {abs(days_remaining)} días"


def _format_work_order_action(view, context, model, name):
    if order_contains_design_service(model):
        return Markup("<span class='text-muted'>No disponible para diseño previo</span>")

    action_url = view.get_url(".work_order_view", order_id=model.id)
    return Markup(
        '<a class="btn btn-default btn-sm" href="{url}">PARTE DE TRABAJO</a>'
    ).format(url=escape(action_url))


def _format_order_paint_progress(view, context, model, name):
    details = [detail for detail in model.order_details if detail.line_type == 'physical']
    if not details:
        return 'Sin líneas físicas'
    progress = paint_progress_for_details(db.session, (detail.id for detail in details))
    rows = [f'Línea {detail.id}: imprimación {progress.get((detail.id, "primer"), 0)}/{detail.quantity}; '
            f'esmalte {progress.get((detail.id, "enamel"), 0)}/{detail.quantity}' for detail in details]
    summary = Markup('<br>').join(escape(row) for row in rows)
    if 'paintwork.index' not in current_app.view_functions:
        return summary
    url = view.get_url('paintwork.index')
    result = summary + Markup('<br><a href="{url}">Abrir sesiones de pintura</a>').format(url=escape(url))
    if model.order_status == 'embalaje' and any(pending_consumption_groups(db.session, model).values()):
        issue_url = view.get_url('paintissues.record', order_id=model.id)
        result += Markup('<form method="post" action="{url}"><input type="hidden" name="csrf_token" value="{token}"><button class="btn btn-default btn-sm" type="submit">Registrar consumo pendiente</button></form>').format(
            url=escape(issue_url), token=escape(issue_admin_csrf_token()))
    return result


def _format_delivery_receipt_action(view, context, model, name):
    if order_contains_design_service(model):
        return Markup("<span class='text-muted'>No disponible para diseño previo</span>")

    action_url = view.get_url(".delivery_receipt_pdf_view", order_id=model.id)
    return Markup(
        '<a class="btn btn-default btn-sm" href="{url}">PARTE DE ENTREGA</a>'
    ).format(url=escape(action_url))


def _format_order_customer_identity(order):
    """Prefer the frozen confirmation identity for accountless manual orders."""
    customer_snapshot = get_order_customer_snapshot(order)
    if isinstance(customer_snapshot, Mapping):
        full_name = " ".join(
            part.strip()
            for part in (
                customer_snapshot.get("firstname"),
                customer_snapshot.get("lastname"),
            )
            if isinstance(part, str) and part.strip()
        )
        email = customer_snapshot.get("email")
        if isinstance(email, str) and email.strip():
            return f"{full_name} · {email.strip()}" if full_name else email.strip()
        if full_name:
            return full_name

    user = getattr(order, "user", None)
    email = getattr(user, "email", None)
    return email or "Cliente sin cuenta"


class OrderAdminView(SafeModelView):
    # New commercial orders must enter through checkout or the reviewed manual-draft flow.
    can_create = False
    can_delete = False
    can_view_details = True
    list_template = "admin/order_list.html"
    extra_css = ["/static/admin/order_sent_email_options.css"]
    extra_js = ["/static/admin/order_sent_email_options.js"]

    @expose('/export-commercial', methods=['GET'])
    def export_commercial(self):
        from datetime import date

        def parse_date(name):
            raw = request.args.get(name, '').strip()
            if not raw:
                return None
            try:
                if len(raw) != 10 or date.fromisoformat(raw).isoformat() != raw:
                    raise ValueError
                return date.fromisoformat(raw)
            except ValueError:
                return None

        if set(request.args) - {'date_from', 'date_to'}:
            return Response('Filtros no validos', status=400)
        start = parse_date('date_from')
        end = parse_date('date_to')
        if ((request.args.get('date_from') and start is None) or
                (request.args.get('date_to') and end is None) or
                (start and end and start > end)):
            return Response('Intervalo de fechas no valido', status=400)
        output = build_workbook(iter_orders(db.session, start, end), start, end)
        response = send_file(
            output, as_attachment=True, download_name='pedidos-comerciales.xlsx',
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response.headers['Cache-Control'] = 'no-store'
        return response

    _ORDER_STATUS_EMAIL_OPTION_FIELDS = (
        'send_sent_status_email',
        'include_receipt_guide_in_sent_email',
        'include_installation_guide_in_sent_email',
        'include_incident_form_in_sent_email',
        'send_delivered_status_email',
        'include_installation_guide_in_delivered_email',
        'include_maintenance_guide_in_delivered_email',
        'photo_request_mode',
        'photo_actual_delivery_on',
    )

    form_columns = [
        'order_status',
        'send_sent_status_email',
        'include_receipt_guide_in_sent_email',
        'include_installation_guide_in_sent_email',
        'include_incident_form_in_sent_email',
        'send_delivered_status_email',
        'include_installation_guide_in_delivered_email',
        'include_maintenance_guide_in_delivered_email',
        'photo_request_mode',
        'photo_actual_delivery_on',
        'estimated_delivery_at',
        'estimated_delivery_note',
        'delivery_change_reason',
    ]

    form_groups = (
        ('Gestión operativa', [
            'order_status',
            'estimated_delivery_at',
            'estimated_delivery_note',
            'delivery_change_reason',
        ]),
        ('Notificaciones del email de estado', [
            'send_sent_status_email',
            'include_receipt_guide_in_sent_email',
            'include_installation_guide_in_sent_email',
            'include_incident_form_in_sent_email',
            'send_delivered_status_email',
            'include_installation_guide_in_delivered_email',
            'include_maintenance_guide_in_delivered_email',
            'photo_request_mode',
            'photo_actual_delivery_on',
        ]),
    )

    # Columnas visibles en la tabla
    column_list = [
        'id',
        'user_id',
        'order_type_label',
        'total_amount',
        'discount_code',
        'discount_value',
        'order_date',
        'invoice_number',
        'locator',
        'order_status',
        'estimated_delivery_at',
        'estimated_delivery_note',
    ]
    column_details_list = [
        *column_list,
        'original_delivery_start_at',
        'original_delivery_end_at',
        'automatic_delivery_at',
        'delivery_history_summary',
        'customer_phone_snapshot',
        'shipping_address_summary',
        'work_order_action',
        'paint_progress_summary',
        'delivery_receipt_action',
    ]

    # Status changes use the full form so transient notification controls remain available.
    column_editable_list = []
    column_searchable_list = ['invoice_number', 'locator', 'discount_code']
    column_filters = [
        'order_status',
        'order_date',
        'estimated_delivery_at',
        'discount_code',
    ]

    column_labels = {
        'user_id': 'Cliente',
        'discount_code': 'Código',
        'discount_value': 'Importe',
        'order_type_label': 'Tipo',
        'total_amount': 'Total (€)',
        'order_date': 'Fecha pedido',
        'invoice_number': 'Factura',
        'locator': 'Localizador',
        'order_status': 'Estado',
        'estimated_delivery_at': 'Entrega estimada',
        'estimated_delivery_note': 'Nota entrega',
        'delivery_change_reason': 'Motivo del cambio de fecha',
        'original_delivery_start_at': 'Inicio del intervalo original',
        'original_delivery_end_at': 'Fin del intervalo original',
        'automatic_delivery_at': 'Fecha automática original',
        'delivery_history_summary': 'Histórico de fechas',
        'customer_phone_snapshot': 'Teléfono',
        'shipping_address_summary': 'Direcci\u00f3n de env\u00edo',
        'work_order_action': 'Fabricación',
        'paint_progress_summary': 'Avance de pintura',
        'delivery_receipt_action': 'Entrega personal',
    }

    column_formatters = {
        'user_id': lambda v, c, m, p: _format_order_customer_identity(m),
        'total_amount': lambda v, c, m, p: f"{(m.total_amount or 0):.2f}€",
        'discount_value': lambda v, c, m, p: f"-{m.discount_value:.2f}€" if m.discount_value else "—",
        'discount_code': lambda v, c, m, p: m.discount_code or "—",
        'order_date': lambda v, c, m, p: (
            (m.order_date + timedelta(hours=2)).strftime("%d/%m/%Y %H:%M") if m.order_date else ''
        ),
        'estimated_delivery_at': lambda v, c, m, p: (
            m.estimated_delivery_at.strftime("%d/%m/%Y") if m.estimated_delivery_at else '—'
        ),
    }
    column_formatters_detail = {
        **column_formatters,
        'original_delivery_start_at': lambda v, c, m, p: m.original_delivery_start_at.strftime('%d/%m/%Y') if m.original_delivery_start_at else 'No registrado',
        'original_delivery_end_at': lambda v, c, m, p: m.original_delivery_end_at.strftime('%d/%m/%Y') if m.original_delivery_end_at else 'No registrado',
        'automatic_delivery_at': lambda v, c, m, p: m.automatic_delivery_at.strftime('%d/%m/%Y') if m.automatic_delivery_at else 'No registrado',
        'delivery_history_summary': lambda v, c, m, p: Markup('<br>').join(
            escape(line) for line in m.delivery_history_summary.splitlines()
        ),
        'invoice_number': _format_order_invoice_detail,
        'customer_phone_snapshot': lambda v, c, m, p: m.customer_phone_snapshot or "—",
        'shipping_address_summary': lambda v, c, m, p: (
            Markup("<br>").join(
                escape(part) for part in (m.shipping_address_summary or "").splitlines()
            ) if m.shipping_address_summary else "—"
        ),
        'work_order_action': lambda v, c, m, p: _format_work_order_action(v, c, m, p),
        'paint_progress_summary': _format_order_paint_progress,
        'delivery_receipt_action': lambda v, c, m, p: _format_delivery_receipt_action(v, c, m, p),
    }

    form_extra_fields = {
        'order_status': SelectField(
            'Estado del Pedido',
            choices=[
                ('pendiente', 'Recibido'),
                ('fabricacion', 'En fabricación'),
                ('pintura', 'En pintura'),
                ('embalaje', 'En embalaje'),
                ('enviado', 'Enviado'),
                ('entregado', 'Entregado')
            ]
        ),
        'send_sent_status_email': BooleanField(
            'Enviar email estándar de pedido enviado',
            default=True,
        ),
        'include_receipt_guide_in_sent_email': BooleanField(
            'Incluir enlace a la guía de recepción del pedido',
            default=True,
        ),
        'include_installation_guide_in_sent_email': BooleanField(
            'Incluir enlace a la guía de instalación de rejas',
            default=True,
        ),
        'include_incident_form_in_sent_email': BooleanField(
            'Incluir enlace al formulario de incidencias',
            default=True,
        ),
        'send_delivered_status_email': BooleanField(
            'Enviar email de pedido entregado',
            default=True,
        ),
        'include_installation_guide_in_delivered_email': BooleanField(
            'Guía de instalación',
            default=True,
        ),
        'include_maintenance_guide_in_delivered_email': BooleanField(
            'Mantenimiento y acabado',
            default=True,
        ),
        'photo_request_mode': SelectField(
            'Fotografías del cliente',
            choices=[
                ('none', 'No solicitar fotografías'),
                ('free', 'Solicitar fotografías sin incentivo'),
                ('incentive', 'Ofrecer 20 € por fotografías aprobadas'),
            ],
            default='none',
        ),
        'photo_actual_delivery_on': DateField(
            'Fecha real de entrega para solicitar fotografías',
            format='%Y-%m-%d',
            render_kw={'placeholder': 'YYYY-MM-DD'},
        ),

        'estimated_delivery_at': DateField(
            'Fecha estimada de entrega',
            format='%Y-%m-%d',
            render_kw={'placeholder': 'YYYY-MM-DD'}
        ),
        'estimated_delivery_note': TextAreaField(
            'Nota (opcional)',
            render_kw={'rows': 2, 'maxlength': 255, 'placeholder': 'p.ej. Retraso por pintura'}
        ),
        'delivery_change_reason': TextAreaField(
            'Motivo del cambio de fecha (opcional)',
            render_kw={'rows': 2, 'maxlength': 255},
        ),
    }

    def edit_form(self, obj=None):
        form = super().edit_form(obj)
        if obj is not None:
            form.order_status.render_kw = {
                **(form.order_status.render_kw or {}),
                "data-original-status": obj.order_status,
            }
            form.photo_request_mode.render_kw = {
                "data-photos-enabled": str(bool(current_app.config.get("CUSTOMER_PHOTOS_ENABLED"))).lower(),
                "data-incentive-enabled": str(bool(current_app.config.get("CUSTOMER_PHOTOS_INCENTIVE_ENABLED")) and not (current_app.config.get("APP_ENV") == "production" and current_app.config.get("CUSTOMER_PHOTOS_INCENTIVE_TEST_MODE"))).lower(),
            }
        return form

    def on_model_change(self, form, model, is_created):
        if is_created:
            raise ValueError("Los pedidos se crean desde checkout o desde un borrador manual confirmado.")
        new_status = form.order_status.data
        if not is_created and order_contains_design_service(model) and new_status != "pendiente":
            raise ValueError("Las solicitudes de diseño no usan estados de fabricación, envío o entrega.")

        for field_name in self._ORDER_STATUS_EMAIL_OPTION_FIELDS:
            model.__dict__.pop(field_name, None)
        model.__dict__.pop('delivery_change_reason', None)

        return super().on_model_change(form, model, is_created)

    def update_model(self, form, model):
        change = self._build_order_update_email_change(form=form, model=model)
        if model.order_status != 'embalaje' and form.order_status.data == 'embalaje':
            try:
                process_paint_consumption(self.session, model.id, actor=(request.authorization.username if request.authorization else 'Administrador'), entering_packaging=True)
            except (ValueError, IntegrityError):
                self.session.rollback()
                flash('No se pudo completar la transición ni registrar los consumos.', 'error')
                return False
        if change.old_estimated_delivery_at != change.new_estimated_delivery_at:
            self.session.add(OrderDeliveryDateChange(
                order=model, previous_date=change.old_estimated_delivery_at,
                new_date=change.new_estimated_delivery_at, source='flask_admin',
                actor=(request.authorization.username if has_request_context() and request.authorization else None),
                reason=(form.delivery_change_reason.data or '').strip()[:255] or None,
            ))
        photo_request = None
        photo_url = None
        options = change.status_email_options or {}
        mode = options.get("photo_request_mode", "none")
        if change.status_changed and change.new_order_status == "entregado" and options.get("send_email") and mode != "none":
            try:
                recipient = get_order_confirmation_recipient_email(model)
                if recipient and photo_promotion_opted_out(recipient, session=self.session):
                    options["photo_request_mode"] = "none"
                    flash("No se enviará la invitación fotográfica: el cliente solicitó la baja. El aviso operativo se mantiene.", "warning")
                else:
                    photo_request, photo_url = create_photo_request(
                        order=model, mode=mode, app=current_app,
                        delivered_on=form.photo_actual_delivery_on.data,
                        email_options={
                            "include_installation_guide": options["include_installation_guide"],
                            "include_maintenance_guide": options["include_maintenance_guide"],
                        },
                        session=self.session,
                    )
            except CustomerPhotoError as exc:
                self.session.rollback()
                flash(str(exc), "error")
                return False
        updated = super().update_model(form, model)
        if updated:
            try:
                if photo_url:
                    options["photo_request_url"] = photo_url
                    options["photo_terms_url"] = photo_request.terms_url
                    options["photo_is_simulation"] = photo_request.is_simulation
                sent = send_order_update_email(
                    order=model,
                    change=change,
                    logger=current_app.logger,
                )
                if photo_request:
                    if sent:
                        photo_request.email_sent_at = utcnow()
                    else:
                        photo_request.email_failed_at = utcnow()
                    self.session.commit()
            except Exception:
                self.session.rollback()
                current_app.logger.exception(
                    "Order update email dispatch failed after commit order_id=%s",
                    model.id,
                )
        return updated

    @staticmethod
    def _build_order_update_email_change(*, form, model):
        old_status = model.order_status
        new_status = form.order_status.data
        options = None
        if old_status != new_status and new_status == "enviado":
            options = {
                "status": "enviado",
                "send_email": bool(form.send_sent_status_email.data),
                "include_receipt_guide": bool(form.include_receipt_guide_in_sent_email.data),
                "include_installation_guide": bool(form.include_installation_guide_in_sent_email.data),
                "include_incident_form": bool(form.include_incident_form_in_sent_email.data),
            }
        elif old_status != new_status and new_status == "entregado":
            options = {
                "status": "entregado",
                "send_email": bool(form.send_delivered_status_email.data),
                "include_installation_guide": bool(form.include_installation_guide_in_delivered_email.data),
                "include_maintenance_guide": bool(form.include_maintenance_guide_in_delivered_email.data),
                "photo_request_mode": form.photo_request_mode.data,
            }

        return OrderUpdateEmailChange(
            old_order_status=old_status,
            new_order_status=new_status,
            old_estimated_delivery_at=model.estimated_delivery_at,
            new_estimated_delivery_at=form.estimated_delivery_at.data,
            old_estimated_delivery_note=model.estimated_delivery_note,
            new_estimated_delivery_note=form.estimated_delivery_note.data,
            status_email_options=options,
        )

    @expose('/issue-invoice/<int:order_id>', methods=['POST'])
    def issue_invoice(self, order_id):
        order = self.session.get(Orders, order_id)
        if not order:
            flash('Pedido no encontrado.', 'error')
            return redirect(self.get_url(".index_view"))

        redirect_url = self.get_url(".details_view", id=order.id)
        request_data = request.get_json(silent=True) if request.is_json else None
        if _admin_invoice_action_has_unexpected_payload() or (
            request_data is not None and (not isinstance(request_data, dict) or request_data)
        ):
            flash('Esta acción no acepta datos fiscales desde el navegador.', 'error')
            return redirect(redirect_url)

        confirmation_context, invoiceability_error = select_invoice_confirmation_context_for_invoice(order)
        if invoiceability_error:
            flash(invoiceability_error, 'error')
            return redirect(redirect_url)

        try:
            result = issue_invoice_for_order(
                db_session=self.session,
                confirmation_context=confirmation_context,
                issuer=build_invoice_issuer_from_config(),
                order=order,
                source="manual",
                actor=invoice_admin_actor_from_basic_auth(request.authorization),
            )
            flash(_admin_issue_invoice_success_message(result), 'success' if result.created else 'info')
        except InvoiceIssueError:
            current_app.logger.warning(
                "Flask Admin invoice issue requested for missing order_id=%s",
                order_id,
            )
            flash('Pedido no encontrado.', 'error')
        except InvoiceSnapshotValidationError as exc:
            current_app.logger.exception(
                "Invalid Flask Admin invoice issue request for order_id=%s",
                order_id,
            )
            if getattr(exc, "field", "") == "issuer":
                flash('La configuración fiscal del emisor no está completa.', 'error')
            else:
                flash('No se puede emitir la factura para este pedido.', 'error')
        except InvoiceNumberError:
            current_app.logger.exception(
                "Flask Admin invoice number allocation failed for order_id=%s",
                order_id,
            )
            flash('No se ha podido reservar un número de factura.', 'error')
        except IntegrityError:
            current_app.logger.exception(
                "Flask Admin ordinary invoice conflict for order_id=%s",
                order_id,
            )
            flash('Ya existe una factura ordinaria para este pedido.', 'error')
        except Exception:
            current_app.logger.exception(
                "Unexpected Flask Admin invoice issue error for order_id=%s",
                order_id,
            )
            flash('No se ha podido emitir la factura.', 'error')

        return redirect(redirect_url)

    @expose('/<int:order_id>/parte-entrega.pdf', methods=['GET'])
    def delivery_receipt_pdf_view(self, order_id):
        order = self.session.get(Orders, order_id)
        if not order:
            flash('Pedido no encontrado.', 'error')
            return redirect(self.get_url('.index_view'))
        if order_contains_design_service(order):
            flash('Los servicios de diseño previo no generan parte de entrega.', 'error')
            return redirect(self.get_url('.details_view', id=order.id))

        try:
            data = build_delivery_receipt(order)
            pdf_bytes = generate_delivery_receipt_pdf(data)
        except DeliveryReceiptValidationError as exc:
            current_app.logger.warning('Invalid delivery receipt order_id=%s: %s', order_id, exc)
            flash('No se ha podido generar el parte de entrega.', 'error')
            return redirect(self.get_url('.details_view', id=order.id))
        except Exception:
            current_app.logger.exception('Unexpected delivery receipt failure order_id=%s', order_id)
            flash('No se ha podido generar el parte de entrega.', 'error')
            return redirect(self.get_url('.details_view', id=order.id))

        locator = ''.join(
            char for char in (data.locator or f'pedido-{order.id}')
            if char.isalnum() or char in ('-', '_')
        ) or f'pedido-{order.id}'
        response = send_file(
            BytesIO(pdf_bytes),
            mimetype='application/pdf',
            as_attachment=True,
            download_name=f'parte-entrega-{locator}.pdf',
        )
        response.cache_control.no_store = True
        return response

    @expose('/<int:order_id>/parte-trabajo/', methods=['GET'])
    def work_order_view(self, order_id):
        order = self.session.get(Orders, order_id)
        if not order:
            flash('Pedido no encontrado.', 'error')
            return redirect(self.get_url('.index_view'))
        if order_contains_design_service(order):
            flash('Los servicios de diseño previo no generan parte de fabricación.', 'error')
            return redirect(self.get_url('.details_view', id=order.id))

        work_order = self.session.query(WorkOrder).filter_by(order_id=order_id).one_or_none()
        if work_order is None:
            return self.render(
                'admin/order_work_order_create.html',
                create_url=self.get_url('.create_work_order_view', order_id=order_id),
                order_detail_url=self.get_url('.details_view', id=order_id),
                csrf_token=issue_admin_csrf_token(),
            )
        data = WorkOrderBuilder.from_work_order(work_order).to_template_context()

        return self.render(
            'admin/order_work_order.html',
            data=data,
            csrf_token=_issue_work_order_csrf_token(),
            observations_url=self.get_url('.update_work_order_observations', order_id=order.id),
            mark_manufactured_url=self.get_url('.mark_work_order_manufactured', order_id=order.id),
            unmark_manufactured_url=self.get_url('.unmark_work_order_manufactured', order_id=order.id),
            pdf_url=self.get_url('.work_order_pdf_view', order_id=order.id),
            order_detail_url=self.get_url('.details_view', id=order.id),
        )

    @expose('/<int:order_id>/parte-trabajo/crear/', methods=['POST'])
    def create_work_order_view(self, order_id):
        order = self.session.get(Orders, order_id)
        if not order or order_contains_design_service(order):
            return Response('Pedido no disponible para fabricación.', 404)
        try:
            actor = request.authorization.username if request.authorization else None
            get_or_create_work_order(db_session=self.session, order=order, created_by=actor)
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            if self.session.query(WorkOrder).filter_by(order_id=order_id).one_or_none() is None:
                raise
        except WorkOrderValidationError as exc:
            self.session.rollback()
            flash(str(exc), 'error')
            return redirect(self.get_url('.details_view', id=order_id))
        except Exception:
            self.session.rollback()
            current_app.logger.exception('Unexpected work-order generation failure order_id=%s', order_id)
            flash('No se ha podido generar el parte de fabricación.', 'error')
            return redirect(self.get_url('.details_view', id=order_id))
        return redirect(self.get_url('.work_order_view', order_id=order_id))

    @expose('/<int:order_id>/parte-trabajo.pdf', methods=['GET'])
    def work_order_pdf_view(self, order_id):
        order = self.session.get(Orders, order_id)
        if not order:
            flash('Pedido no encontrado.', 'error')
            return redirect(self.get_url('.index_view'))
        if order_contains_design_service(order):
            flash('Los servicios de diseño previo no generan parte de fabricación.', 'error')
            return redirect(self.get_url('.details_view', id=order.id))

        work_order = self.session.query(WorkOrder).filter_by(order_id=order.id).one_or_none()
        if work_order is None:
            flash('Genera primero el parte de fabricación.', 'error')
            return redirect(self.get_url('.work_order_view', order_id=order.id))
        try:
            data = WorkOrderBuilder.from_work_order(work_order)
            pdf_bytes = generate_work_order_pdf(data)
        except (WorkOrderValidationError, ValueError) as exc:
            current_app.logger.warning('Invalid work-order PDF request order_id=%s: %s', order_id, exc)
            flash('No se ha podido generar el PDF del parte.', 'error')
            return redirect(self.get_url('.work_order_view', order_id=order.id))
        except Exception:
            current_app.logger.exception('Unexpected work-order PDF failure order_id=%s', order_id)
            flash('No se ha podido generar el PDF del parte.', 'error')
            return redirect(self.get_url('.work_order_view', order_id=order.id))

        locator = ''.join(
            char for char in (data.order.get('locator') or f'pedido-{order.id}')
            if char.isalnum() or char in ('-', '_')
        ) or f'pedido-{order.id}'
        return send_file(
            BytesIO(pdf_bytes),
            mimetype='application/pdf',
            as_attachment=True,
            download_name=f'parte-fabricacion-{locator}.pdf',
        )

    @expose('/<int:order_id>/parte-trabajo/marcar-fabricado/', methods=['POST'])
    def mark_work_order_manufactured(self, order_id):
        return self._update_work_order_manufactured(order_id, manufactured=True)

    @expose('/<int:order_id>/parte-trabajo/desmarcar-fabricado/', methods=['POST'])
    def unmark_work_order_manufactured(self, order_id):
        return self._update_work_order_manufactured(order_id, manufactured=False)

    def _update_work_order_manufactured(self, order_id, *, manufactured):
        redirect_url = self.get_url('.work_order_view', order_id=order_id)
        order = self.session.get(Orders, order_id)
        if not order:
            flash('Pedido no encontrado.', 'error')
            return redirect(self.get_url('.index_view'))
        if order_contains_design_service(order):
            flash('Los servicios de diseño previo no generan parte de fabricación.', 'error')
            return redirect(self.get_url('.details_view', id=order.id))
        if not _valid_work_order_csrf_token(request.form.get('csrf_token')):
            flash('La sesión del formulario ha caducado. Vuelve a intentarlo.', 'error')
            return redirect(redirect_url)
        if request.form.get('confirm_manufactured') != 'yes':
            flash('Confirma la operación de fabricación antes de continuar.', 'error')
            return redirect(redirect_url)

        work_order = self.session.query(WorkOrder).filter_by(order_id=order.id).one_or_none()
        if work_order is None:
            flash('Genera primero el parte de fabricación.', 'error')
            return redirect(redirect_url)

        if manufactured:
            work_order.manufactured_at = datetime.now(timezone.utc)
            work_order.manufactured_by = (request.authorization or {}).get('username')
            message = 'Parte marcado como fabricado.'
        else:
            work_order.manufactured_at = None
            work_order.manufactured_by = None
            message = 'Parte desmarcado como fabricado.'
        try:
            self.session.commit()
        except Exception:
            self.session.rollback()
            current_app.logger.exception('Work-order manufactured state update failed order_id=%s', order_id)
            flash('No se ha podido actualizar el estado de fabricación.', 'error')
        else:
            flash(message, 'success')
        return redirect(redirect_url)

    @expose('/<int:order_id>/parte-trabajo/observaciones/', methods=['POST'])
    def update_work_order_observations(self, order_id):
        order = self.session.get(Orders, order_id)
        redirect_url = self.get_url('.work_order_view', order_id=order_id)
        if not order:
            flash('Pedido no encontrado.', 'error')
            return redirect(self.get_url('.index_view'))
        if order_contains_design_service(order):
            flash('Los servicios de diseño previo no generan parte de fabricación.', 'error')
            return redirect(self.get_url('.details_view', id=order.id))
        if not _valid_work_order_csrf_token(request.form.get('csrf_token')):
            flash('La sesión del formulario ha caducado. Vuelve a intentarlo.', 'error')
            return redirect(redirect_url)

        work_order = self.session.query(WorkOrder).filter_by(order_id=order.id).one_or_none()
        if work_order is None:
            flash('Genera primero el parte de fabricación.', 'error')
            return redirect(redirect_url)

        notes = (request.form.get('internal_notes') or '').strip()
        if len(notes) > 4000:
            flash('Las observaciones de fabricación no pueden superar 4000 caracteres.', 'error')
            return redirect(redirect_url)

        work_order.internal_notes = notes or None
        try:
            self.session.commit()
        except Exception:
            self.session.rollback()
            current_app.logger.exception('Unexpected work-order observation update failure order_id=%s', order_id)
            flash('No se han podido guardar las observaciones de fabricación.', 'error')
        else:
            flash('Observaciones de fabricación guardadas.', 'success')
        return redirect(redirect_url)


    # Hook para evitar errores al borrar por FK: eliminar detalles primero
    def on_model_delete(self, model):
        self.session.query(WorkOrder).filter_by(order_id=model.id).delete(synchronize_session=False)
        self.session.query(OrderDetails).filter_by(order_id=model.id).delete(synchronize_session=False)

    column_default_sort = ('order_date', True)



def _format_cart_added_at(view, context, model, name):
    from datetime import timezone
    from zoneinfo import ZoneInfo

    value = model.added_at
    if value is None:
        return ''
    utc_value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return utc_value.astimezone(ZoneInfo('Europe/Madrid')).strftime('%d/%m/%Y %H:%M')


class CartAdminView(SafeModelView):
    column_list = ('usuario_email', 'product_display', 'alto', 'ancho', 'anclaje', 'color', 'quantity', 'precio_total', 'added_at', 'cart_reminder')

    column_labels = {
        'usuario_email': 'Usuario (Email)',
        'product_display': 'Producto',
        'alto': 'Alto',
        'ancho': 'Ancho',
        'anclaje': 'Anclaje',
        'color': 'Color',
        'quantity': 'Ud.',
        'precio_total': 'Precio Total',
        'added_at': 'Añadido el',
        'cart_reminder': 'Recordatorio'
    }

    form_columns = ['usuario_id', 'producto_id', 'alto', 'ancho', 'anclaje', 'color', 'quantity', 'precio_total', 'added_at']
    column_formatters = {
        'usuario_email': lambda v, c, m, p: m.user.email if m.user else 'Sin usuario',
        'precio_total': lambda v, c, m, p: f"{(m.precio_total * m.quantity):.2f}€" if m.precio_total and m.quantity else '0.00 €',
        'product_display': lambda v, c, m, p: m.product.nombre if m.product else f'ID {m.producto_id}',
        'added_at': _format_cart_added_at,
        'cart_reminder': _format_cart_reminder,
    }

    def scaffold_list_columns(self):
        columns = super().scaffold_list_columns()
        if 'usuario_email' not in columns:
            columns.append('usuario_email')
        if 'product_display' not in columns:
            columns.append('product_display')
        return columns

    column_default_sort = ('added_at', True)

    @expose('/send-cart-reminder/<int:cart_id>', methods=['POST'])
    def send_cart_reminder(self, cart_id):
        cart_item = self.session.get(Cart, cart_id)
        if not cart_item or not cart_item.user:
            flash('Carrito no encontrado.', 'error')
            return redirect(self.get_url('.index_view'))

        try:
            frontend_base_url = (
                current_app.config.get('FRONTEND_URL') or 'https://www.metalwolft.com'
            ).rstrip('/')
            send_manual_cart_reminder(
                db_session=self.session,
                user=cart_item.user,
                cart_url=f'{frontend_base_url}/cart',
                logger=current_app.logger,
            )
            flash('Recordatorio de carrito enviado correctamente.', 'success')
        except CartReminderIneligibleError as exc:
            current_app.logger.info('Cart reminder rejected user_id=%s', cart_item.usuario_id)
            flash(str(exc), 'warning')
        except CartReminderDeliveryError:
            current_app.logger.error('Cart reminder delivery failed user_id=%s', cart_item.usuario_id)
            flash('No se pudo enviar el recordatorio del carrito.', 'error')
        except Exception:
            current_app.logger.exception('Unexpected cart reminder error user_id=%s', cart_item.usuario_id)
            flash('No se pudo enviar el recordatorio del carrito.', 'error')

        return redirect(self.get_url('.index_view'))


class OrderDetailsAdminView(SafeModelView):
    # Confirmed order lines are immutable commercial snapshots. They are created only
    # by the canonical order-creation service.
    can_create = False
    can_edit = False
    can_delete = False
    column_list = [
        'order_id', 'locator', 'cliente', 'line_type_label', 'product_name',
        'quantity', 'alto', 'ancho', 'anclaje', 'color',
        'precio_total', 'shipping_cost', 'total_con_envio'
    ]

    column_labels = {
        'order_id': 'Pedido ID',
        'locator': 'Localizador',
        'cliente': 'Cliente',
        'line_type_label': 'Tipo',
        'product_name': 'Producto',
        'quantity': 'Ud.',
        'alto': 'Alto',
        'ancho': 'Ancho',
        'anclaje': 'Anclaje',
        'color': 'Color',
        'precio_total': 'Precio Total',
        'shipping_cost': 'Coste Envío',
        'total_con_envio': 'Total con Envío'
    }

    column_formatters = {
        'locator': lambda v, c, m, p: m.order.locator if m.order else '',
        'cliente': lambda v, c, m, p: _format_order_customer_identity(m.order) if m.order else '',
        'product_name': lambda v, c, m, p: (
            f"Diseño previo · {m.product.nombre}" if m.line_type == "design_service" and m.product
            else (m.product.nombre if m.product else '')
        ),
        'anclaje': lambda v, c, m, p: "—" if m.line_type == "design_service" else (m.anclaje or "—"),
        'color': lambda v, c, m, p: "—" if m.line_type == "design_service" else (m.color or "—"),
        'precio_total': lambda v, c, m, p: f"{m.precio_total * m.quantity:.2f} €" if m.precio_total and m.quantity else '0.00 €',
        'shipping_cost': lambda v, c, m, p: "—" if m.line_type == "design_service" else (f"{m.shipping_cost:.2f} €" if m.shipping_cost else "0.00 €"),
        'total_con_envio': lambda v, c, m, p: (
            f"{m.precio_total * m.quantity:.2f} €" if m.line_type == "design_service"
            else f"{(m.precio_total * m.quantity + (m.shipping_cost or 0)):.2f} €"
        ),
    }
    column_details_list = column_list

    def scaffold_list_columns(self):
        columns = super().scaffold_list_columns()
        if 'locator' not in columns:
            columns.append('locator')
        if 'cliente' not in columns:
            columns.append('cliente')
        if 'product_name' not in columns:
            columns.append('product_name')
        return columns

    def on_model_change(self, form, model, is_created):
        if model.line_type == "design_service":
            raise ValueError("Las líneas de diseño previo solo se crean desde su checkout exclusivo.")
        order = db.session.get(Orders, model.order_id) if model.order_id else None
        if order:
            try:
                assert_order_accepts_physical_detail(order)
            except DesignServiceValidationError as exc:
                raise ValueError(str(exc)) from exc
        return super().on_model_change(form, model, is_created)

    column_default_sort = ('order_id', True)


class ManualOrderDraftAdminFormError(ValueError):
    """A safe, human-readable validation error for the manual-order editor."""


class ManualOrderDraftForm(Form):
    """Human fields only; derived commercial data is never submitted by the admin."""

    customer_mode = SelectField(
        "Tipo de cliente",
        choices=[
            (ManualOrderDraft.CUSTOMER_MODE_REGISTERED_USER, "Cliente registrado"),
            (ManualOrderDraft.CUSTOMER_MODE_MANUAL_CUSTOMER, "Cliente sin cuenta"),
        ],
        validators=[validators.DataRequired()],
        default=ManualOrderDraft.CUSTOMER_MODE_REGISTERED_USER,
    )
    user_id = SelectField(
        "Usuario existente",
        coerce=int,
        validators=[validators.Optional()],
    )
    user_email = StringField(
        "Email del cliente",
        validators=[validators.Optional(), validators.Length(max=254)],
    )
    firstname = StringField("Nombre", validators=[validators.Optional(), validators.Length(max=100)])
    lastname = StringField("Apellidos", validators=[validators.Optional(), validators.Length(max=100)])
    phone = StringField("Teléfono", validators=[validators.Optional(), validators.Length(max=50)])
    legal_name = StringField("Nombre o razón social", validators=[validators.Optional(), validators.Length(max=255)])
    tax_id = StringField("NIF/CIF", validators=[validators.Optional(), validators.Length(max=20)])
    billing_address = StringField("Dirección fiscal", validators=[validators.Optional(), validators.Length(max=200)])
    billing_postal_code = StringField("Código postal fiscal", validators=[validators.Optional(), validators.Length(max=20)])
    billing_city = StringField("Ciudad fiscal", validators=[validators.Optional(), validators.Length(max=100)])
    billing_province = StringField("Provincia fiscal", validators=[validators.Optional(), validators.Length(max=100)])
    billing_country_code = StringField(
        "País fiscal",
        validators=[validators.Optional(), validators.Length(max=2)],
    )
    shipping_same_as_billing = BooleanField("La dirección de envío coincide con la fiscal")
    shipping_address = StringField("Dirección de envío", validators=[validators.Optional(), validators.Length(max=200)])
    shipping_postal_code = StringField("Código postal de envío", validators=[validators.Optional(), validators.Length(max=20)])
    shipping_city = StringField("Ciudad de envío", validators=[validators.Optional(), validators.Length(max=100)])
    shipping_province = StringField("Provincia de envío", validators=[validators.Optional(), validators.Length(max=100)])
    shipping_country_code = StringField(
        "País de envío",
        validators=[validators.Optional(), validators.Length(max=2)],
    )
    discount_code = StringField("Código de descuento", validators=[validators.Optional(), validators.Length(max=50)])
    estimated_delivery_at = DateField(
        "Fecha estimada de entrega",
        format="%Y-%m-%d",
        validators=[validators.Optional()],
        render_kw={"type": "date"},
    )
    estimated_delivery_note = TextAreaField(
        "Nota de entrega",
        validators=[validators.Optional(), validators.Length(max=255)],
        render_kw={"rows": 2},
    )
    payment_method = SelectField(
        "Método de pago externo",
        choices=[
            ("", "Selecciona un método"),
            ("bank_transfer", "Transferencia bancaria"),
            ("cash", "Efectivo"),
            ("external_other", "Otro pago externo"),
        ],
        validators=[validators.Optional()],
    )
    payment_reference = StringField("Referencia de pago", validators=[validators.Optional(), validators.Length(max=255)])
    payment_confirmed_at = DateTimeField(
        "Fecha y hora de confirmación del pago",
        format="%Y-%m-%dT%H:%M",
        validators=[validators.Optional()],
        render_kw={"type": "datetime-local"},
    )
    payment_note = TextAreaField(
        "Nota o evidencia de pago",
        validators=[validators.Optional()],
        render_kw={"rows": 3},
    )
    internal_note = TextAreaField(
        "Nota interna",
        validators=[validators.Optional()],
        render_kw={"rows": 3},
    )

    def __init__(self, *args, user_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.user_id.choices = [(0, "Selecciona un usuario")] + list(user_choices)


_MANUAL_ORDER_DRAFT_LINE_FIELDS = (
    "product_id",
    "quantity",
    "alto",
    "ancho",
    "anclaje",
    "color",
    "screw_option",
)
_MANUAL_ORDER_DRAFT_MAX_LINES = 100


def _manual_order_draft_user_choices(db_session):
    users = db_session.query(Users).order_by(Users.email.asc()).all()
    choices = []
    emails = {}
    profiles = {}
    for user in users:
        full_name = " ".join(
            part for part in (user.firstname, user.lastname) if isinstance(part, str) and part.strip()
        ).strip()
        label = f"{user.email} — {full_name}" if full_name else user.email
        choices.append((user.id, label))
        emails[user.id] = user.email
        profiles[user.id] = {
            "email": user.email or "",
            "firstname": user.firstname or "",
            "lastname": user.lastname or "",
            "phone": user.phone or "",
            "legal_name": full_name,
            "tax_id": user.CIF or "",
            "billing_address": user.billing_address or "",
            "billing_postal_code": user.billing_postal_code or "",
            "billing_city": user.billing_city or "",
            "shipping_address": user.shipping_address or "",
            "shipping_postal_code": user.shipping_postal_code or "",
            "shipping_city": user.shipping_city or "",
        }
    return choices, emails, profiles


def _manual_order_draft_form_initial_data(draft):
    if draft is None:
        return {}

    customer = draft.customer_draft if isinstance(draft.customer_draft, Mapping) else {}
    data = {
        "customer_mode": (
            draft.customer_mode or ManualOrderDraft.CUSTOMER_MODE_REGISTERED_USER
        ),
        "user_id": draft.user_id or 0,
        "user_email": customer.get("email") or getattr(getattr(draft, "user", None), "email", "") or "",
        "discount_code": draft.discount_code or "",
        "estimated_delivery_at": draft.estimated_delivery_at,
        "estimated_delivery_note": draft.estimated_delivery_note or "",
        "payment_method": draft.payment_method or "",
        "payment_reference": draft.payment_reference or "",
        "payment_confirmed_at": draft.payment_confirmed_at,
        "payment_note": draft.payment_note or "",
        "internal_note": draft.internal_note or "",
    }
    for field_name in (
        "firstname",
        "lastname",
        "phone",
        "legal_name",
        "tax_id",
        "billing_address",
        "billing_postal_code",
        "billing_city",
        "billing_province",
        "billing_country_code",
        "shipping_address",
        "shipping_postal_code",
        "shipping_city",
        "shipping_province",
        "shipping_country_code",
    ):
        data[field_name] = customer.get(field_name) or ""
    data["shipping_same_as_billing"] = _manual_order_draft_shipping_matches_billing(customer)
    return data


def _manual_order_draft_shipping_matches_billing(customer):
    if not isinstance(customer, Mapping):
        return False

    suffixes = ("address", "postal_code", "city", "province", "country_code")
    billing_values = [customer.get(f"billing_{suffix}") for suffix in suffixes]
    if not any(billing_values):
        return False
    return all(
        customer.get(f"shipping_{suffix}") == customer.get(f"billing_{suffix}")
        for suffix in suffixes
    )


def _manual_order_draft_line_rows(draft=None, formdata=None):
    if formdata is not None:
        columns = {
            field_name: formdata.getlist(f"line_{field_name}[]")
            for field_name in _MANUAL_ORDER_DRAFT_LINE_FIELDS
        }
        count = max((len(values) for values in columns.values()), default=0)
        rows = []
        for index in range(min(count, _MANUAL_ORDER_DRAFT_MAX_LINES)):
            rows.append(
                {
                    field_name: columns[field_name][index] if index < len(columns[field_name]) else ""
                    for field_name in _MANUAL_ORDER_DRAFT_LINE_FIELDS
                }
            )
        return rows or [{}]

    lines = tuple(getattr(draft, "lines", ()) or ())
    rows = [
        {
            "product_id": line.product_id,
            "quantity": line.quantity,
            "alto": line.alto,
            "ancho": line.ancho,
            "anclaje": line.anclaje,
            "color": line.color,
            "screw_option": line.screw_option,
        }
        for line in lines
    ]
    return rows or [{}]


def _manual_order_draft_screw_options():
    options = {}
    for anchorage_options in CONFIGURATOR_SCREW_OPTIONS.values():
        for value, rule in anchorage_options.items():
            options.setdefault(value, rule["label"])
    options[SCREW_OPTION_NOT_APPLICABLE] = "No aplica"
    return tuple(options.items())


def _manual_order_draft_line_payload(formdata, db_session):
    columns = {
        field_name: formdata.getlist(f"line_{field_name}[]")
        for field_name in _MANUAL_ORDER_DRAFT_LINE_FIELDS
    }
    count = max((len(values) for values in columns.values()), default=0)
    if count > _MANUAL_ORDER_DRAFT_MAX_LINES:
        raise ManualOrderDraftAdminFormError("El borrador no puede incluir más de 100 configuraciones.")
    if any(len(values) != count for values in columns.values()):
        raise ManualOrderDraftAdminFormError("Las configuraciones del borrador no son válidas.")

    raw_rows = [
        {field_name: columns[field_name][index] for field_name in _MANUAL_ORDER_DRAFT_LINE_FIELDS}
        for index in range(count)
    ]
    nonempty_rows = [row for row in raw_rows if any(str(value or "").strip() for value in row.values())]
    if not nonempty_rows:
        return []

    product_ids = []
    for row in nonempty_rows:
        product_ids.append(_manual_order_draft_positive_integer(row["product_id"], "Producto"))

    products = {
        product.id: product
        for product in db_session.query(Products).filter(Products.id.in_(product_ids)).all()
    }
    missing_ids = sorted(set(product_ids) - set(products))
    if missing_ids:
        raise ManualOrderDraftAdminFormError("Una configuración incluye un producto inexistente.")

    known_screw_options = {
        option
        for options in CONFIGURATOR_SCREW_OPTIONS.values()
        for option in options
    }
    known_screw_options.add(SCREW_OPTION_NOT_APPLICABLE)

    payload = []
    for position, row in enumerate(nonempty_rows):
        product_id = product_ids[position]
        quantity = _manual_order_draft_positive_integer(row["quantity"], "Cantidad")
        alto = _manual_order_draft_positive_dimension(row["alto"], "Alto")
        ancho = _manual_order_draft_positive_dimension(row["ancho"], "Ancho")
        anclaje = _manual_order_draft_required_line_choice(row["anclaje"], "Anclaje")
        color = _manual_order_draft_required_line_choice(row["color"], "Color")
        screw_option = _manual_order_draft_required_line_choice(row["screw_option"], "Tornillería")

        if anclaje not in CONFIGURATOR_ANCHORAGES:
            raise ManualOrderDraftAdminFormError("Selecciona un anclaje válido.")
        if color not in CONFIGURATOR_COLORS:
            raise ManualOrderDraftAdminFormError("Selecciona un color válido.")
        if screw_option not in known_screw_options:
            raise ManualOrderDraftAdminFormError("Selecciona una opción de tornillería válida.")

        payload.append(
            {
                "product_id": product_id,
                "quantity": quantity,
                "alto": alto,
                "ancho": ancho,
                "anclaje": anclaje,
                "color": color,
                "screw_option": screw_option,
            }
        )
    return payload


def _manual_order_draft_positive_integer(value, label):
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise ManualOrderDraftAdminFormError(f"{label} debe ser un número entero positivo.") from None
    if parsed < 1:
        raise ManualOrderDraftAdminFormError(f"{label} debe ser un número entero positivo.")
    return parsed


def _manual_order_draft_positive_dimension(value, label):
    try:
        parsed = float(str(value).strip())
    except (TypeError, ValueError):
        raise ManualOrderDraftAdminFormError(f"{label} debe ser una medida positiva.") from None
    if not math.isfinite(parsed) or parsed <= 0:
        raise ManualOrderDraftAdminFormError(f"{label} debe ser una medida positiva.")
    return parsed


def _manual_order_draft_required_line_choice(value, label):
    normalized = str(value or "").strip()
    if not normalized or len(normalized) > 50:
        raise ManualOrderDraftAdminFormError(f"{label} no es válido.")
    return normalized


def _manual_order_draft_customer_from_form(form, user, customer_mode):
    customer = {
        "firstname": form.firstname.data,
        "lastname": form.lastname.data,
        "email": user.email if customer_mode == ManualOrderDraft.CUSTOMER_MODE_REGISTERED_USER else form.user_email.data,
        "phone": form.phone.data,
        "legal_name": form.legal_name.data,
        "tax_id": form.tax_id.data,
        "billing_address": form.billing_address.data,
        "billing_postal_code": form.billing_postal_code.data,
        "billing_city": form.billing_city.data,
        "billing_province": form.billing_province.data,
        "billing_country_code": form.billing_country_code.data,
        "shipping_address": form.shipping_address.data,
        "shipping_postal_code": form.shipping_postal_code.data,
        "shipping_city": form.shipping_city.data,
        "shipping_province": form.shipping_province.data,
        "shipping_country_code": form.shipping_country_code.data,
    }
    if form.shipping_same_as_billing.data:
        for suffix in ("address", "postal_code", "city", "province", "country_code"):
            customer[f"shipping_{suffix}"] = customer.get(f"billing_{suffix}")
    try:
        return normalize_customer_snapshot(
            customer,
            require_checkout_fields=False,
            validate_address_groups=False,
        )
    except CustomerSnapshotValidationError as exc:
        raise ManualOrderDraftAdminFormError(str(exc)) from exc


def _manual_order_draft_normalized_discount_code(value):
    normalized = str(value or "").strip().upper()
    return normalized or None


def _manual_order_draft_optional_text(value):
    normalized = str(value or "").strip()
    return normalized or None


def _manual_order_draft_lines_match(existing_lines, payload):
    existing = tuple(existing_lines or ())
    if len(existing) != len(payload):
        return False
    for line, values in zip(existing, payload):
        if (
            line.product_id != values["product_id"]
            or line.quantity != values["quantity"]
            or line.alto != values["alto"]
            or line.ancho != values["ancho"]
            or line.anclaje != values["anclaje"]
            or line.color != values["color"]
            or line.screw_option != values["screw_option"]
        ):
            return False
    return True


def _replace_manual_order_draft_lines(db_session, draft, payload):
    # Delete first so the per-draft position constraint remains valid after a reorder.
    draft.lines.clear()
    db_session.flush()
    for position, values in enumerate(payload):
        draft.lines.append(ManualOrderDraftLine(position=position, **values))


def _manual_order_draft_quote_view(quote_snapshot):
    if not isinstance(quote_snapshot, Mapping):
        return None

    lines = []
    for line in quote_snapshot.get("lines") or ():
        if not isinstance(line, Mapping):
            continue
        lines.append(
            {
                "product_name": str(line.get("product_name") or "Producto"),
                "quantity": line.get("quantity"),
                "alto": line.get("alto"),
                "ancho": line.get("ancho"),
                "anclaje": line.get("anclaje"),
                "color": line.get("color"),
                "screw_option": line.get("screw_option"),
                "unit_price": _manual_order_draft_money(line.get("unit_price")),
                "screw_supplement": _manual_order_draft_money(line.get("screw_supplement")),
                "line_total": _manual_order_draft_money(line.get("line_total")),
            }
        )

    return {
        "lines": lines,
        "subtotal": _manual_order_draft_money(quote_snapshot.get("subtotal")),
        "shipping_cost": _manual_order_draft_money(quote_snapshot.get("shipping_cost")),
        "discount_code": quote_snapshot.get("discount_code"),
        "discount_percent": quote_snapshot.get("discount_percent"),
        "discount_amount": _manual_order_draft_money(quote_snapshot.get("discount_amount")),
        "total_amount": _manual_order_draft_money(quote_snapshot.get("total_amount")),
    }


def _manual_order_draft_money(value):
    try:
        return f"{Decimal(str(value)).quantize(Decimal('0.01')):.2f} €"
    except (InvalidOperation, TypeError, ValueError):
        return "—"


def _manual_order_draft_status_label(status):
    return {
        ManualOrderDraft.STATUS_DRAFT: "Borrador",
        ManualOrderDraft.STATUS_ISSUED: "Pedido creado",
        ManualOrderDraft.STATUS_CANCELLED: "Cancelado",
    }.get(status, "—")


class ManualOrderDraftAdminView(SafeModelView):
    """Human Admin adapter for the canonical manual-order draft services."""

    can_create = True
    can_edit = True
    can_delete = False
    can_view_details = True
    list_template = "admin/manual_order_draft_list.html"
    extra_css = ["/static/admin/manual_order_draft.css"]
    extra_js = ["/static/admin/manual_order_draft.js"]
    column_list = [
        "id",
        "customer_mode",
        "user_id",
        "customer_email",
        "last_quote_snapshot",
        "status",
        "payment_method",
        "estimated_delivery_at",
        "created_at",
        "updated_at",
        "issued_order_id",
    ]
    column_labels = {
        "customer_mode": "Tipo de cliente",
        "user_id": "Cliente",
        "customer_email": "Email",
        "last_quote_snapshot": "Total revisado",
        "status": "Estado",
        "payment_method": "Pago externo",
        "estimated_delivery_at": "Entrega estimada",
        "created_at": "Creado",
        "updated_at": "Actualizado",
        "issued_order_id": "Pedido creado",
    }
    column_filters = ["status", "payment_method", "created_at"]
    column_searchable_list = ["user.email"]
    column_default_sort = ("created_at", True)
    column_formatters = {
        "customer_mode": lambda view, context, model, name: _manual_order_draft_customer_mode_label(model.customer_mode),
        "user_id": lambda view, context, model, name: _manual_order_draft_user_display(model),
        "customer_email": lambda view, context, model, name: model.customer_email or "—",
        "last_quote_snapshot": lambda view, context, model, name: _manual_order_draft_reviewed_total(model),
        "status": lambda view, context, model, name: _manual_order_draft_status_label(model.status),
        "payment_method": lambda view, context, model, name: _manual_order_draft_payment_method_label(model.payment_method),
        "estimated_delivery_at": lambda view, context, model, name: (
            model.estimated_delivery_at.strftime("%d/%m/%Y") if model.estimated_delivery_at else "—"
        ),
        "created_at": lambda view, context, model, name: _manual_order_draft_datetime_label(model.created_at),
        "updated_at": lambda view, context, model, name: _manual_order_draft_datetime_label(model.updated_at),
        "issued_order_id": lambda view, context, model, name: _manual_order_draft_order_link(model),
    }
    column_formatters_detail = column_formatters

    @expose("/new/", methods=["GET", "POST"])
    def create_view(self):
        if request.method == "POST":
            if not _valid_work_order_csrf_token(request.form.get("csrf_token")):
                flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
                return redirect(self.get_url(".create_view"))

            form, products, user_emails, user_profiles = self._manual_order_draft_form(formdata=request.form)
            line_rows = _manual_order_draft_line_rows(formdata=request.form)
            if not form.validate():
                flash("Revisa los datos del borrador.", "error")
                return self._render_manual_order_draft_form(
                    form=form,
                    products=products,
                    user_emails=user_emails,
                    user_profiles=user_profiles,
                    line_rows=line_rows,
                )

            try:
                draft = self._save_manual_order_draft(form, request.form)
                self.session.commit()
            except ManualOrderDraftAdminFormError as exc:
                flash(str(exc), "error")
                return self._render_manual_order_draft_form(
                    form=form,
                    products=products,
                    user_emails=user_emails,
                    user_profiles=user_profiles,
                    line_rows=line_rows,
                )
            except Exception:
                self.session.rollback()
                current_app.logger.exception("Manual order draft creation failed")
                flash("No se ha podido guardar el borrador manual.", "error")
                return self._render_manual_order_draft_form(
                    form=form,
                    products=products,
                    user_emails=user_emails,
                    user_profiles=user_profiles,
                    line_rows=line_rows,
                )

            flash("Borrador de pedido manual creado.", "success")
            return redirect(self.get_url(".edit_view", id=draft.id))

        form, products, user_emails, user_profiles = self._manual_order_draft_form()
        return self._render_manual_order_draft_form(
            form=form,
            products=products,
            user_emails=user_emails,
            user_profiles=user_profiles,
            line_rows=_manual_order_draft_line_rows(),
        )

    @expose("/edit/", methods=["GET", "POST"])
    def edit_view(self):
        draft = self.get_one(request.args.get("id"))
        if draft is None:
            flash("Borrador de pedido manual no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        if not draft.is_editable:
            return self._redirect_noneditable_manual_order_draft(draft)

        if request.method == "POST":
            if not _valid_work_order_csrf_token(request.form.get("csrf_token")):
                flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
                return redirect(self.get_url(".edit_view", id=draft.id))

            form, products, user_emails, user_profiles = self._manual_order_draft_form(draft=draft, formdata=request.form)
            line_rows = _manual_order_draft_line_rows(formdata=request.form)
            if not form.validate():
                flash("Revisa los datos del borrador.", "error")
                return self._render_manual_order_draft_form(
                    draft=draft,
                    form=form,
                    products=products,
                    user_emails=user_emails,
                    user_profiles=user_profiles,
                    line_rows=line_rows,
                )

            try:
                self._save_manual_order_draft(form, request.form, draft=draft)
                self.session.commit()
            except ManualOrderDraftAdminFormError as exc:
                flash(str(exc), "error")
                return self._render_manual_order_draft_form(
                    draft=draft,
                    form=form,
                    products=products,
                    user_emails=user_emails,
                    user_profiles=user_profiles,
                    line_rows=line_rows,
                )
            except Exception:
                self.session.rollback()
                current_app.logger.exception("Manual order draft update failed draft_id=%s", draft.id)
                flash("No se ha podido guardar el borrador manual.", "error")
                return redirect(self.get_url(".edit_view", id=draft.id))

            flash("Borrador de pedido manual actualizado.", "success")
            return redirect(self.get_url(".edit_view", id=draft.id))

        form, products, user_emails, user_profiles = self._manual_order_draft_form(draft=draft)
        return self._render_manual_order_draft_form(
            draft=draft,
            form=form,
            products=products,
            user_emails=user_emails,
            user_profiles=user_profiles,
            line_rows=_manual_order_draft_line_rows(draft=draft),
        )

    @expose("/details/")
    def details_view(self):
        draft = self.get_one(request.args.get("id"))
        if draft is None:
            flash("Borrador de pedido manual no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        return self.render(
            "admin/manual_order_draft_detail.html",
            draft=draft,
            review_current=is_manual_order_draft_review_current(draft),
            quote_view=_manual_order_draft_quote_view(draft.last_quote_snapshot),
            status_label=_manual_order_draft_status_label(draft.status),
            order_url=self._issued_manual_order_url(draft),
            edit_url=self.get_url(".edit_view", id=draft.id) if draft.is_editable else None,
            review_url=self.get_url(".review_draft", draft_id=draft.id) if draft.is_editable else None,
            issue_url=self.get_url(".confirm_issue", draft_id=draft.id) if draft.is_editable else None,
            cancel_url=self.get_url(".cancel_draft", draft_id=draft.id) if draft.is_editable else None,
            csrf_token=_issue_work_order_csrf_token(),
        )

    @expose("/<int:draft_id>/review/", methods=["POST"])
    def review_draft(self, draft_id):
        redirect_url = self.get_url(".edit_view", id=draft_id)
        if not _valid_work_order_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(redirect_url)

        draft = self.session.get(ManualOrderDraft, draft_id)
        if draft is None:
            flash("Borrador de pedido manual no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        if not draft.is_editable:
            return self._redirect_noneditable_manual_order_draft(draft)

        try:
            review_manual_order_draft(db_session=self.session, draft=draft)
            self.session.commit()
        except ManualOrderDraftError as exc:
            self.session.rollback()
            current_app.logger.warning("Manual order draft review rejected draft_id=%s", draft_id)
            flash(str(exc), "error")
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Manual order draft review failed draft_id=%s", draft_id)
            flash("No se ha podido recalcular el pedido manual.", "error")
        else:
            flash("Presupuesto revisado y validado con precios autoritativos.", "success")
        return redirect(redirect_url)

    @expose("/<int:draft_id>/confirmar-pedido/", methods=["GET", "POST"])
    def confirm_issue(self, draft_id):
        draft = self.session.get(ManualOrderDraft, draft_id)
        if draft is None:
            flash("Borrador de pedido manual no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        if draft.is_issued and draft.issued_order_id:
            flash("Este borrador ya creó un pedido.", "info")
            return redirect(url_for("orders.details_view", id=draft.issued_order_id))
        if not draft.is_editable:
            return self._redirect_noneditable_manual_order_draft(draft)

        if request.method == "GET":
            if not is_manual_order_draft_review_current(draft):
                flash("Recalcula y valida el borrador antes de confirmarlo.", "error")
                return redirect(self.get_url(".edit_view", id=draft.id))
            return self.render(
                "admin/manual_order_draft_confirm.html",
                draft=draft,
                quote_view=_manual_order_draft_quote_view(draft.last_quote_snapshot),
                action_url=self.get_url(".confirm_issue", draft_id=draft.id),
                cancel_url=self.get_url(".details_view", id=draft.id),
                csrf_token=_issue_work_order_csrf_token(),
            )

        if not _valid_work_order_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(self.get_url(".confirm_issue", draft_id=draft.id))
        if request.form.get("confirm_issue") != "confirmed":
            flash("Confirma la creación del pedido antes de continuar.", "error")
            return redirect(self.get_url(".confirm_issue", draft_id=draft.id))

        try:
            issue_result = issue_manual_order_draft(
                db_session=self.session,
                draft_id=draft.id,
                actor=invoice_admin_actor_from_basic_auth(request.authorization),
            )
            self.session.commit()
        except ManualOrderDraftIssueError as exc:
            self.session.rollback()
            current_app.logger.warning("Manual order draft issuance rejected draft_id=%s", draft_id)
            flash(str(exc), "error")
            return redirect(self.get_url(".details_view", id=draft.id))
        except IntegrityError:
            self.session.rollback()
            current_app.logger.exception("Manual order draft issuance integrity failure draft_id=%s", draft_id)
            flash("No se ha podido crear el pedido manual por un conflicto de integridad.", "error")
            return redirect(self.get_url(".details_view", id=draft.id))
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Manual order draft issuance failed draft_id=%s", draft_id)
            flash("No se ha podido crear el pedido manual.", "error")
            return redirect(self.get_url(".details_view", id=draft.id))

        order = issue_result.order
        if issue_result.created:
            try:
                send_order_confirmation_email(
                    user=order.user,
                    order=order,
                    mail_username=current_app.config.get("MAIL_USERNAME"),
                    logger=current_app.logger,
                )
            except Exception:
                current_app.logger.exception(
                    "Manual order confirmation email failed order_id=%s",
                    order.id,
                )

        flash(f"Pedido manual {order.locator or order.id} creado correctamente.", "success")
        return redirect(url_for("orders.details_view", id=order.id))

    @expose("/<int:draft_id>/cancelar/", methods=["GET", "POST"])
    def cancel_draft(self, draft_id):
        draft = self.session.get(ManualOrderDraft, draft_id)
        if draft is None:
            flash("Borrador de pedido manual no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        if not draft.is_editable:
            return self._redirect_noneditable_manual_order_draft(draft)

        if request.method == "GET":
            return self.render(
                "admin/manual_order_draft_cancel_confirm.html",
                draft=draft,
                action_url=self.get_url(".cancel_draft", draft_id=draft.id),
                cancel_url=self.get_url(".details_view", id=draft.id),
                csrf_token=_issue_work_order_csrf_token(),
            )

        if not _valid_work_order_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(self.get_url(".cancel_draft", draft_id=draft.id))
        if request.form.get("confirm_cancel") != "cancelled":
            flash("Confirma la cancelación del borrador antes de continuar.", "error")
            return redirect(self.get_url(".cancel_draft", draft_id=draft.id))

        try:
            locked_draft = (
                self.session.query(ManualOrderDraft)
                .filter(ManualOrderDraft.id == draft.id)
                .with_for_update()
                .one_or_none()
            )
            if locked_draft is None or not locked_draft.is_editable:
                raise ManualOrderDraftAdminFormError("El borrador ya no puede cancelarse.")
            # Preserve all draft evidence and any reviewed quote for auditability.
            locked_draft.status = ManualOrderDraft.STATUS_CANCELLED
            self.session.commit()
        except ManualOrderDraftAdminFormError as exc:
            self.session.rollback()
            flash(str(exc), "error")
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Manual order draft cancellation failed draft_id=%s", draft_id)
            flash("No se ha podido cancelar el borrador manual.", "error")
        else:
            flash("Borrador de pedido manual cancelado.", "success")
        return redirect(self.get_url(".details_view", id=draft.id))

    def delete_model(self, model):
        flash("Los borradores manuales se cancelan; no se eliminan.", "error")
        return False

    def _manual_order_draft_form(self, *, draft=None, formdata=None):
        user_choices, user_emails, user_profiles = _manual_order_draft_user_choices(self.session)
        form = ManualOrderDraftForm(
            formdata=formdata,
            data=_manual_order_draft_form_initial_data(draft),
            user_choices=user_choices,
        )
        selected_user_id = form.user_id.data
        if (
            form.customer_mode.data == ManualOrderDraft.CUSTOMER_MODE_REGISTERED_USER
            and selected_user_id
        ):
            form.user_email.data = user_emails.get(selected_user_id, "")
        products = self.session.query(Products).order_by(Products.nombre.asc()).all()
        return form, products, user_emails, user_profiles

    def _render_manual_order_draft_form(
        self,
        *,
        form,
        products,
        user_emails,
        user_profiles,
        line_rows,
        draft=None,
    ):
        review_current = bool(draft and is_manual_order_draft_review_current(draft))
        return self.render(
            "admin/manual_order_draft_edit.html",
            draft=draft,
            form=form,
            products=products,
            user_emails=user_emails,
            user_profiles=user_profiles,
            line_rows=line_rows,
            configurator_anchorages=CONFIGURATOR_ANCHORAGES,
            configurator_colors=CONFIGURATOR_COLORS,
            screw_options=_manual_order_draft_screw_options(),
            quote_view=_manual_order_draft_quote_view(
                draft.last_quote_snapshot if draft is not None else None
            ),
            review_current=review_current,
            csrf_token=_issue_work_order_csrf_token(),
            form_action=self.get_url(".edit_view", id=draft.id) if draft else self.get_url(".create_view"),
            detail_url=self.get_url(".details_view", id=draft.id) if draft else None,
            review_url=self.get_url(".review_draft", draft_id=draft.id) if draft else None,
            issue_url=self.get_url(".confirm_issue", draft_id=draft.id) if draft else None,
            cancel_url=self.get_url(".cancel_draft", draft_id=draft.id) if draft else None,
        )

    def _save_manual_order_draft(self, form, formdata, *, draft=None):
        customer_mode = _manual_order_draft_customer_mode(form.customer_mode.data)
        user = None
        if customer_mode == ManualOrderDraft.CUSTOMER_MODE_REGISTERED_USER:
            user = self.session.get(Users, form.user_id.data)
            if user is None:
                raise ManualOrderDraftAdminFormError("Selecciona un usuario existente.")
        customer_draft = _manual_order_draft_customer_from_form(form, user, customer_mode)
        line_payload = _manual_order_draft_line_payload(formdata, self.session)
        values = {
            "customer_mode": customer_mode,
            "user_id": user.id if user is not None else None,
            "customer_draft": customer_draft,
            "discount_code": _manual_order_draft_normalized_discount_code(form.discount_code.data),
            "estimated_delivery_at": form.estimated_delivery_at.data,
            "estimated_delivery_note": _manual_order_draft_optional_text(form.estimated_delivery_note.data),
            "payment_method": _manual_order_draft_optional_text(form.payment_method.data),
            "payment_reference": _manual_order_draft_optional_text(form.payment_reference.data),
            "payment_confirmed_at": form.payment_confirmed_at.data,
            "payment_note": _manual_order_draft_optional_text(form.payment_note.data),
            "internal_note": _manual_order_draft_optional_text(form.internal_note.data),
        }

        if draft is None:
            draft = ManualOrderDraft(
                status=ManualOrderDraft.STATUS_DRAFT,
                created_by=invoice_admin_actor_from_basic_auth(request.authorization),
                **values,
            )
            self.session.add(draft)
            for position, line_values in enumerate(line_payload):
                draft.lines.append(ManualOrderDraftLine(position=position, **line_values))
            invalidate_manual_order_draft_review(draft)
            return draft

        commercial_changed = (
            draft.customer_mode != values["customer_mode"]
            or draft.user_id != values["user_id"]
            or dict(draft.customer_draft or {}) != values["customer_draft"]
            or draft.discount_code != values["discount_code"]
            or draft.estimated_delivery_at != values["estimated_delivery_at"]
            or draft.estimated_delivery_note != values["estimated_delivery_note"]
            or not _manual_order_draft_lines_match(draft.lines, line_payload)
        )
        for field_name, value in values.items():
            setattr(draft, field_name, value)
        if not _manual_order_draft_lines_match(draft.lines, line_payload):
            _replace_manual_order_draft_lines(self.session, draft, line_payload)
        if commercial_changed:
            invalidate_manual_order_draft_review(draft)
        return draft

    def _redirect_noneditable_manual_order_draft(self, draft):
        if draft.is_issued and draft.issued_order_id:
            flash("El borrador ya emitido es de solo lectura.", "info")
            return redirect(url_for("orders.details_view", id=draft.issued_order_id))
        if draft.is_cancelled:
            flash("El borrador cancelado es de solo lectura.", "info")
        else:
            flash("El borrador no está disponible para esta acción.", "error")
        return redirect(self.get_url(".details_view", id=draft.id))

    def _issued_manual_order_url(self, draft):
        if not draft.issued_order_id:
            return None
        return url_for("orders.details_view", id=draft.issued_order_id)


def _manual_order_draft_user_display(draft):
    if draft.customer_mode == ManualOrderDraft.CUSTOMER_MODE_MANUAL_CUSTOMER:
        return "Cliente sin cuenta"
    user = getattr(draft, "user", None)
    if user is None:
        return "Usuario no disponible"
    full_name = " ".join(
        part for part in (user.firstname, user.lastname) if isinstance(part, str) and part.strip()
    ).strip()
    return f"{full_name} · {user.email}" if full_name else user.email


def _manual_order_draft_customer_mode(value):
    if value in {
        ManualOrderDraft.CUSTOMER_MODE_REGISTERED_USER,
        ManualOrderDraft.CUSTOMER_MODE_MANUAL_CUSTOMER,
    }:
        return value
    raise ManualOrderDraftAdminFormError("Selecciona un tipo de cliente válido.")


def _manual_order_draft_customer_mode_label(value):
    return {
        ManualOrderDraft.CUSTOMER_MODE_REGISTERED_USER: "Cliente registrado",
        ManualOrderDraft.CUSTOMER_MODE_MANUAL_CUSTOMER: "Cliente sin cuenta",
    }.get(value, "—")


def _manual_order_draft_reviewed_total(draft):
    quote = getattr(draft, "last_quote_snapshot", None)
    if not isinstance(quote, Mapping):
        return "—"
    return _manual_order_draft_money(quote.get("total_amount"))


def _manual_order_draft_payment_method_label(payment_method):
    return {
        "bank_transfer": "Transferencia bancaria",
        "cash": "Efectivo",
        "external_other": "Otro pago externo",
    }.get(payment_method, "—")


def _manual_order_draft_datetime_label(value):
    return value.strftime("%d/%m/%Y %H:%M") if hasattr(value, "strftime") else "—"


def _manual_order_draft_order_link(draft):
    if not draft.issued_order_id:
        return "—"
    return Markup('<a href="{url}">Pedido #{order_id}</a>').format(
        url=escape(url_for("orders.details_view", id=draft.issued_order_id)),
        order_id=escape(draft.issued_order_id),
    )


class FavoritesAdminView(SafeModelView):
    column_list = ('id', 'usuario_email', 'producto_nombre')

    column_labels = {
        'usuario_email': 'Usuario',
        'producto_nombre': 'Producto'
    }

    column_formatters = {
        'usuario_email': lambda v, c, m, p: m.usuario.email if m.usuario else '—',
        'producto_nombre': lambda v, c, m, p: m.producto.nombre if m.producto else f'ID {m.producto_id}',
    }

    def scaffold_list_columns(self):
        columns = super().scaffold_list_columns()
        if 'usuario_email' not in columns:
            columns.append('usuario_email')
        if 'producto_nombre' not in columns:
            columns.append('producto_nombre')
        return columns

    can_create = False
    can_edit = False


def _format_admin_invoice_nullable(value):
    return value if value not in (None, "") else "—"


def _format_admin_invoice_value(view, context, model, name):
    return _format_admin_invoice_nullable(getattr(model, name, None))


def _format_admin_invoice_amount(view, context, model, name):
    value = getattr(model, name, None)
    if value is None:
        return "—"
    try:
        return f"{value:.2f}€"
    except (TypeError, ValueError):
        return str(value)


def _format_admin_invoice_datetime(view, context, model, name):
    value = getattr(model, name, None)
    if not value:
        return "—"
    if hasattr(value, "strftime"):
        return (value + timedelta(hours=2)).strftime("%d/%m/%Y %H:%M")
    return str(value)


def _format_admin_invoice_pdf_available(view, context, model, name):
    if not getattr(model, name, None):
        return "—"
    download_url = view.get_url(".download_pdf", invoice_id=model.id)
    return Markup('<a href="{}">Descargar PDF</a>').format(download_url)


def _format_admin_invoice_pdf_detail(view, context, model, name):
    has_pdf = bool(getattr(model, name, None))
    status = _format_admin_invoice_pdf_available(view, context, model, name) if has_pdf else Markup("PDF pendiente")
    action_url = view.get_url(".generate_pdf", invoice_id=model.id)
    button_label = "Regenerar PDF" if has_pdf else "Generar PDF"
    confirm_attr = (
        Markup(' onsubmit="return confirm(\'¿Seguro que quieres regenerar el PDF existente?\');"')
        if has_pdf
        else Markup("")
    )

    return Markup(
        '<div class="invoice-pdf-admin-action">'
        '<div>{status}</div>'
        '<form method="post" action="{action_url}" style="margin-top: 8px;"{confirm_attr}>'
        '<input type="hidden" name="csrf_token" value="{csrf_token}">'
        '<button type="submit" class="btn btn-warning btn-sm">{button_label}</button>'
        '</form>'
        '</div>'
    ).format(
        status=status,
        action_url=action_url,
        csrf_token=issue_admin_csrf_token(),
        confirm_attr=confirm_attr,
        button_label=button_label,
    )


def _admin_invoice_pdf_success_message(*, regenerate, previous_pdf_path, result):
    if not regenerate and previous_pdf_path == result.pdf_path:
        return "El PDF ya estaba generado."
    if regenerate:
        return "PDF regenerado correctamente."
    return "PDF generado correctamente."


def _find_invoice_sale_accounting_entry(view, invoice):
    for entry in (getattr(invoice, "accounting_entries", None) or []):
        if entry.entry_type == AccountingEntry.ENTRY_TYPE_SALE:
            return entry

    invoice_id = getattr(invoice, "id", None)
    if not invoice_id:
        return None

    return (
        view.session.query(AccountingEntry)
        .filter_by(invoice_id=invoice_id, entry_type=AccountingEntry.ENTRY_TYPE_SALE)
        .one_or_none()
    )


def _format_admin_invoice_accounting_status(view, context, model, name):
    entry = _find_invoice_sale_accounting_entry(view, model)
    if not entry:
        return "Sin registrar"
    return _format_admin_accounting_status_label(entry.status)


def _format_admin_accounting_status_label(status):
    labels = {
        AccountingEntry.STATUS_PENDING: "Registrada",
        AccountingEntry.STATUS_RECORDED: "Contabilizada",
        AccountingEntry.STATUS_FAILED: "Con error",
    }
    return labels.get(status, _format_admin_invoice_nullable(status))


def _format_admin_invoice_accounting_detail(view, context, model, name):
    entry = _find_invoice_sale_accounting_entry(view, model)
    export_url = view.get_url(".export_accounting")
    aeat_export_url = view.get_url(".export_aeat_accounting")

    if entry:
        return Markup(
            '<div class="invoice-accounting-admin-action">'
            '<div>{status}</div>'
            '<div style="margin-top: 8px;">'
            '<a class="btn btn-default btn-sm" href="{export_url}">Exportar Excel de ingresos</a>'
            ' <a class="btn btn-default btn-sm" href="{aeat_export_url}">Exportar libro AEAT de ingresos</a>'
            '</div>'
            '</div>'
        ).format(
            status=_format_admin_accounting_status_label(entry.status),
            export_url=export_url,
            aeat_export_url=aeat_export_url,
        )

    if not getattr(model, "invoice_number", None) or not getattr(model, "issued_at", None):
        return Markup("Factura no emitida")

    action_url = view.get_url(".record_accounting", invoice_id=model.id)
    return Markup(
        '<div class="invoice-accounting-admin-action">'
        '<div>Sin registrar</div>'
        '<form method="post" action="{action_url}" style="margin-top: 8px;">'
        '<input type="hidden" name="csrf_token" value="{csrf_token}">'
        '<button type="submit" class="btn btn-primary btn-sm">Registrar contabilidad</button>'
        '</form>'
        '<div style="margin-top: 8px;">'
        '<a class="btn btn-default btn-sm" href="{export_url}">Exportar Excel de ingresos</a>'
        ' <a class="btn btn-default btn-sm" href="{aeat_export_url}">Exportar libro AEAT de ingresos</a>'
        '</div>'
        '</div>'
    ).format(
        action_url=action_url,
        csrf_token=issue_admin_csrf_token(),
        export_url=export_url,
        aeat_export_url=aeat_export_url,
    )


def _format_admin_invoice_email_detail(view, context, model, name):
    status = getattr(model, name, None)
    if not getattr(model, "invoice_number", None) or not getattr(model, "issued_at", None):
        return Markup("Factura no emitida")

    action_url = view.get_url(".send_invoice_email", invoice_id=model.id)
    button_label = "Reenviar factura" if status == EMAIL_STATUS_SENT else "Enviar factura"
    confirm_attr = (
        ' onsubmit="return confirm(\'La factura ya consta como enviada. ¿Quieres reenviarla?\')"'
        if status == EMAIL_STATUS_SENT
        else ""
    )

    return Markup(
        '<div class="invoice-email-admin-action">'
        '<div>{status}</div>'
        '<form method="post" action="{action_url}" style="margin-top: 8px;"{confirm_attr}>'
        '<input type="hidden" name="csrf_token" value="{csrf_token}">'
        '<button type="submit" class="btn btn-primary btn-sm">{button_label}</button>'
        '</form>'
        '</div>'
    ).format(
        status=_format_admin_invoice_nullable(status),
        action_url=action_url,
        csrf_token=issue_admin_csrf_token(),
        confirm_attr=Markup(confirm_attr),
        button_label=button_label,
    )


def _persist_admin_invoice_email_failure(session, invoice_id, attempts_before):
    failed_invoice = session.get(Invoices, invoice_id)
    if not failed_invoice:
        return

    failed_invoice.email_status = EMAIL_STATUS_FAILED
    failed_invoice.email_attempts = int(attempts_before or 0) + 1
    failed_invoice.email_last_error = "No se pudo enviar el email de factura."
    session.commit()


def _find_invoice_verifactu_registration_record(view, invoice):
    for record in (getattr(invoice, "verifactu_records", None) or []):
        if record.record_type == VeriFactuRecord.RECORD_TYPE_ALTA:
            return record

    invoice_id = getattr(invoice, "id", None)
    if not invoice_id:
        return None

    return (
        view.session.query(VeriFactuRecord)
        .filter_by(invoice_id=invoice_id, record_type=VeriFactuRecord.RECORD_TYPE_ALTA)
        .one_or_none()
    )


def _format_admin_verifactu_record_link(view, record):
    record_url = view.get_url("verifacturecord.details_view", id=record.id)
    return Markup('<a href="{url}">Ver registro #{record_id}</a>').format(
        url=record_url,
        record_id=record.id,
    )


def _format_admin_invoice_verifactu_detail(view, context, model, name):
    record = _find_invoice_verifactu_registration_record(view, model)

    if record:
        record_link = _format_admin_verifactu_record_link(view, record)
        if record.status == VeriFactuRecord.STATUS_READY:
            fingerprint = getattr(record, "fingerprint", None)
            fingerprint_label = f"{fingerprint[:12]}..." if fingerprint else "—"
            return Markup(
                '<div class="invoice-verifactu-admin-action">'
                '<div>Preparado</div>'
                '<div>Secuencia: {sequence}</div>'
                '<div>Huella: {fingerprint}</div>'
                '<div style="margin-top: 8px;">{record_link}</div>'
                '</div>'
            ).format(
                sequence=_format_admin_invoice_nullable(record.chain_sequence),
                fingerprint=fingerprint_label,
                record_link=record_link,
            )

        return Markup(
            '<div class="invoice-verifactu-admin-action">'
            '<div>Generado</div>'
            '<div>ID registro: {record_id}</div>'
            '<div style="margin-top: 8px;">{record_link}</div>'
            '</div>'
        ).format(record_id=record.id, record_link=record_link)

    if not getattr(model, "invoice_number", None) or not getattr(model, "issued_at", None):
        return Markup("Factura no emitida")

    action_url = view.get_url(".generate_verifactu_record", invoice_id=model.id)
    return Markup(
        '<div class="invoice-verifactu-admin-action">'
        '<div>No generado</div>'
        '<form method="post" action="{action_url}" style="margin-top: 8px;">'
        '<input type="hidden" name="csrf_token" value="{csrf_token}">'
        '<button type="submit" class="btn btn-primary btn-sm">GENERAR REGISTRO VERIFACTU</button>'
        '</form>'
        '</div>'
    ).format(action_url=action_url, csrf_token=issue_admin_csrf_token())


def _admin_invoice_accounting_success_message(*, already_existed):
    if already_existed:
        return "La factura ya tenía registro contable."
    return "Registro contable creado correctamente."


def _admin_invoice_action_has_unexpected_payload():
    return bool(
        request.args
        or set(request.form) - {"csrf_token"}
        or (request.get_json(silent=True) or {})
    )


def _admin_accounting_export_folder():
    configured_folder = current_app.config.get("ACCOUNTING_EXPORT_FOLDER") or os.getenv("ACCOUNTING_EXPORT_FOLDER")
    if configured_folder:
        return configured_folder

    instance_path = getattr(current_app, "instance_path", None)
    if instance_path:
        return os.path.join(instance_path, "accounting_exports")

    return os.path.join(os.getcwd(), ".tmp_accounting_exports")


def _find_invoice_corrective_invoice(view, invoice):
    invoice_id = getattr(invoice, "id", None)
    if not invoice_id:
        return None

    return (
        view.session.query(Invoices)
        .filter(
            Invoices.original_invoice_id == invoice_id,
            Invoices.invoice_type == CORRECTIVE_INVOICE_TYPE,
        )
        .order_by(Invoices.id.asc())
        .first()
    )


def _invoice_supports_total_rectification(invoice):
    snapshot = getattr(invoice, "invoice_snapshot", None)
    return (
        getattr(invoice, "invoice_type", None) == ORDINARY_INVOICE_TYPE
        and bool(getattr(invoice, "invoice_number", None))
        and getattr(invoice, "issued_at", None) is not None
        and isinstance(snapshot, Mapping)
        and snapshot.get("schema_version") == 2
    )


def _is_matching_admin_total_rectification(invoice, reason, aeat_type):
    snapshot = getattr(invoice, "invoice_snapshot", None)
    operation = snapshot.get("operation") if isinstance(snapshot, Mapping) else None
    rectification = operation.get("rectification") if isinstance(operation, Mapping) else None
    return (
        getattr(invoice, "rectification_type", None) == 'differences'
        and getattr(invoice, "rectification_reason", None) == reason
        and getattr(invoice, "rectification_aeat_type", None) == aeat_type
        and isinstance(rectification, Mapping)
        and rectification.get("rectification_scope") == 'total'
        and rectification.get("aeat_type") == aeat_type
    )


def _format_admin_invoice_type_detail(view, context, model, name):
    invoice_type = _format_admin_invoice_value(view, context, model, name)
    if getattr(model, "invoice_type", None) == CORRECTIVE_INVOICE_TYPE:
        original = getattr(model, "original_invoice", None)
        aeat_type = getattr(model, "rectification_aeat_type", None) or "Sin clasificación AEAT"
        if original and getattr(original, "id", None):
            original_url = view.get_url(".details_view", id=original.id)
            detail = Markup(
                '<div>{invoice_type}</div><div style="margin-top: 8px;">'
                '<a href="{original_url}">Ver factura original {original_number}</a>'
                '<div style="margin-top: 4px;">Tipo fiscal AEAT: {aeat_type}</div>'
                '</div>'
            ).format(
                invoice_type=invoice_type,
                original_url=original_url,
                original_number=_format_admin_invoice_nullable(original.invoice_number),
                aeat_type=aeat_type,
            )
            if is_legacy_rectification_eligible_for_manual_classification(model):
                confirmation_url = view.get_url(".classify_legacy_rectification_aeat", invoice_id=model.id)
                detail += Markup(
                    '<div style="margin-top: 8px;"><a class="btn btn-warning btn-sm" href="{url}">'
                    'CLASIFICAR AEAT RECTIFICATIVA LEGACY</a></div>'
                ).format(url=confirmation_url)
            return detail
        return invoice_type

    corrective = _find_invoice_corrective_invoice(view, model)
    if corrective:
        corrective_url = view.get_url(".details_view", id=corrective.id)
        return Markup(
            '<div>{invoice_type}</div><div style="margin-top: 8px;">'
            '<a href="{corrective_url}">Ver rectificativa {corrective_number}</a>'
            '</div>'
        ).format(
            invoice_type=invoice_type,
            corrective_url=corrective_url,
            corrective_number=_format_admin_invoice_nullable(corrective.invoice_number),
        )

    if not _invoice_supports_total_rectification(model):
        return invoice_type

    confirmation_url = view.get_url(".issue_total_rectification", invoice_id=model.id)
    return Markup(
        '<div>{invoice_type}</div><div style="margin-top: 8px;">'
        '<a class="btn btn-danger btn-sm" href="{confirmation_url}">'
        'EMITIR RECTIFICATIVA TOTAL</a></div>'
    ).format(invoice_type=invoice_type, confirmation_url=confirmation_url)


def _admin_total_rectification_success_message(result):
    if result.created:
        return f"Factura rectificativa {result.invoice_number} emitida correctamente."
    return f"Ya existe la factura rectificativa {result.invoice_number}."


def _format_supplier_invoice_registration(view, context, model, name):
    if model.status == SupplierInvoice.STATUS_REGISTERED:
        detail = Markup("<span class='label label-success'>Registrada</span>")
        if is_legacy_supplier_invoice_eligible_for_manual_classification(model):
            action_url = view.get_url(".classify_legacy_expense_aeat", supplier_invoice_id=model.id)
            detail += Markup(
                '<div style="margin-top: 8px;"><a class="btn btn-warning btn-sm" href="{url}">'
                'CLASIFICAR GASTO AEAT LEGACY</a></div>'
            ).format(url=action_url)
        return detail
    if model.status == SupplierInvoice.STATUS_CANCELLED:
        return Markup("<span class='label label-default'>Cancelada</span>")

    action_url = view.get_url(".confirm_register", supplier_invoice_id=model.id)
    return Markup(
        '<a class="btn btn-primary btn-sm" href="{action_url}">CONFIRMAR Y REGISTRAR</a>'
    ).format(action_url=action_url)


def _format_supplier_invoice_hash(view, context, model, name):
    snapshot_hash = getattr(model, name, None)
    if not snapshot_hash:
        return "—"
    return f"{snapshot_hash[:12]}…"


SUPPLIER_DOCUMENT_UPLOAD_AND_PROCESS_TOKEN_SESSION_KEY = "supplier_document_upload_and_process"


def _issue_supplier_document_upload_csrf_token():
    return issue_admin_csrf_token()


def _valid_supplier_document_upload_csrf_token(token):
    return valid_admin_csrf_token(token)


def _issue_supplier_document_upload_and_process_token():
    token = secrets.token_urlsafe(32)
    session[SUPPLIER_DOCUMENT_UPLOAD_AND_PROCESS_TOKEN_SESSION_KEY] = token
    return token


def _consume_supplier_document_upload_and_process_token(token):
    expected_token = session.get(SUPPLIER_DOCUMENT_UPLOAD_AND_PROCESS_TOKEN_SESSION_KEY)
    if not (
        expected_token
        and token
        and hmac.compare_digest(str(expected_token), str(token))
    ):
        return False
    session.pop(SUPPLIER_DOCUMENT_UPLOAD_AND_PROCESS_TOKEN_SESSION_KEY, None)
    return True


def _format_supplier_invoice_documents(view, context, model, name):
    documents = list(getattr(model, "documents", []) or [])
    upload_url = view.get_url(".upload_document", supplier_invoice_id=model.id)
    if not documents:
        if model.status == SupplierInvoice.STATUS_REGISTERED:
            return Markup("<span class='text-muted'>Sin documentos adjuntos</span>")
        return Markup(
            '<a class="btn btn-default btn-sm" href="{upload_url}">SUBIR DOCUMENTO</a>'
        ).format(upload_url=upload_url)

    items = []
    for document in documents:
        download_url = view.get_url(".download_document", document_id=document.id)
        delete_action = ""
        if can_delete_supplier_invoice_document(document):
            delete_url = view.get_url(".delete_document", document_id=document.id)
            delete_action = (
                ' <a class="btn btn-danger btn-xs" href="{delete_url}">ELIMINAR DOCUMENTO</a>'.format(
                    delete_url=delete_url
                )
            )
        items.append(
            '<li>{filename} <span class="text-muted">({mime}, {size} bytes, {hash}…)</span> '
            '<a class="btn btn-default btn-xs" href="{download_url}">DESCARGAR</a>{delete_action}</li>'.format(
                filename=document.original_filename,
                mime=document.mime_type,
                size=document.file_size,
                hash=document.sha256[:12],
                download_url=download_url,
                delete_action=delete_action,
            )
        )
    upload_action = ""
    if model.status != SupplierInvoice.STATUS_REGISTERED:
        upload_action = (
            '<p><a class="btn btn-default btn-sm" href="{upload_url}">SUBIR DOCUMENTO</a></p>'.format(
                upload_url=upload_url,
            )
        )
    return Markup("<ul>{items}</ul>{upload_action}").format(
        items=Markup("".join(items)),
        upload_action=Markup(upload_action),
    )


def _format_supplier_invoice_extraction(view, context, model, name):
    if model.status == SupplierInvoice.STATUS_REGISTERED:
        return Markup("<span class='text-muted'>No disponible tras registrar</span>")
    documents = list(getattr(model, "documents", []) or [])
    if not documents:
        return Markup("<span class='text-muted'>Sube un documento para extraer datos</span>")
    csrf_token = _issue_supplier_document_upload_csrf_token()
    actions = []
    for document in documents:
        action_url = view.get_url(".extract_document", document_id=document.id)
        actions.append(
            '<form method="post" action="{action_url}" style="display: inline; margin-right: 4px;">'
            '<input type="hidden" name="csrf_token" value="{csrf_token}">'
            '<button type="submit" class="btn btn-default btn-xs">EXTRAER DATOS</button>'
            '</form>'.format(action_url=action_url, csrf_token=csrf_token)
        )
    return Markup("".join(actions))


def _supplier_document_redirect_url(view, document):
    if document.supplier_invoice_id:
        return view.get_url(".details_view", id=document.supplier_invoice_id)
    return view.get_url(".index_view")


def _cleanup_supplier_document_after_commit_failure(storage_key):
    try:
        get_supplier_invoice_document_storage(current_app).delete_document(storage_key=storage_key)
    except Exception:
        current_app.logger.error("Supplier document cleanup after database failure was unsuccessful")


class SupplierInvoiceTaxBreakdownInlineFieldList(InlineModelFormList):
    widget = RenderTemplateWidget("admin/supplier_invoice_tax_breakdowns_inline.html")


class SupplierInvoiceInlineModelConverter(InlineModelConverter):
    inline_field_list_type = SupplierInvoiceTaxBreakdownInlineFieldList


class ManualInvoiceDraftLineInlineFieldList(InlineModelFormList):
    widget = RenderTemplateWidget("admin/manual_invoice_draft_lines_inline.html")


class ManualInvoiceDraftInlineModelConverter(InlineModelConverter):
    inline_field_list_type = ManualInvoiceDraftLineInlineFieldList


def _supplier_invoice_registration_error_message(error):
    message = str(error)
    known_messages = {
        "Campo obligatorio ausente: supplier_legal_name.": "Indica la razón social o nombre del proveedor.",
        "Campo obligatorio ausente: supplier_tax_id.": "Indica el NIF/CIF del proveedor.",
        "Campo obligatorio ausente: supplier_invoice_number.": "Indica el número de factura del proveedor.",
        "Campo obligatorio ausente: issue_date.": "Indica la fecha de expedición.",
        "Fecha no válida: issue_date.": "Indica una fecha de expedición válida.",
        "Importe no válido: total_amount.": "Indica un total de factura válido.",
        "Importe no válido: tax_base.": "Revisa los importes del desglose de IVA.",
        "Importe no válido: tax_rate.": "Revisa los importes del desglose de IVA.",
        "Importe no válido: tax_amount.": "Revisa los importes del desglose de IVA.",
        "Importe no válido: deductible_tax_amount.": "Revisa los importes del desglose de IVA.",
        "Debe existir al menos un desglose de IVA.": message,
        "El total no coincide con la suma de las bases y cuotas de IVA.": message,
        "La cuota deducible no puede superar la cuota soportada.": message,
        "Selecciona un concepto de gasto AEAT válido.": message,
        "El concepto de gasto AEAT seleccionado está fuera del alcance nacional actual.": message,
        "Confirma expresamente el uso de G01 para este proveedor.": message,
        "El gasto deducible debe estar entre cero y el total de la factura.": message,
    }
    return known_messages.get(message, "No se ha podido registrar la factura recibida. Revisa sus datos fiscales.")


class SupplierInvoiceAdminView(SafeModelView):
    can_view_details = True
    column_default_sort = ("created_at", True)
    list_template = "admin/supplier_invoice_list.html"
    inline_models = (SupplierInvoiceTaxBreakdown,)
    inline_model_form_converter = SupplierInvoiceInlineModelConverter
    extra_js = ["/static/admin/supplier_invoice_tax_breakdowns.js"]
    column_list = [
        "id",
        "reception_number",
        "supplier_legal_name",
        "supplier_tax_id",
        "supplier_invoice_number",
        "issue_date",
        "total_amount",
        "status",
        "registration_action",
    ]
    column_details_list = [
        "id",
        "reception_number",
        "supplier_legal_name",
        "supplier_tax_id",
        "supplier_country_code",
        "supplier_tax_id_type",
        "supplier_invoice_number",
        "issue_date",
        "operation_date",
        "received_at",
        "registered_at",
        "registered_by",
        "concept",
        "aeat_expense_concept_code",
        "expense_deductible_amount",
        "currency",
        "total_amount",
        "fiscal_invoice_type",
        "tax_treatment",
        "special_regime_key",
        "status",
        "source",
        "documents",
        "extraction_action",
        "tax_breakdowns",
        "snapshot_schema_version",
        "snapshot_hash",
        "registration_action",
    ]
    column_searchable_list = [
        "supplier_legal_name",
        "supplier_tax_id",
        "supplier_invoice_number",
    ]
    column_filters = ["status", "issue_date", "registered_at", "created_at"]
    column_sortable_list = [
        "id",
        "reception_number",
        "supplier_legal_name",
        "supplier_invoice_number",
        "issue_date",
        "total_amount",
        "status",
        "created_at",
    ]
    column_labels = {
        "reception_number": "N.º recepción",
        "supplier_legal_name": "Proveedor",
        "supplier_tax_id": "NIF/CIF proveedor",
        "supplier_country_code": "País proveedor",
        "supplier_tax_id_type": "Tipo identificador",
        "supplier_invoice_number": "N.º factura proveedor",
        "issue_date": "Fecha expedición",
        "operation_date": "Fecha operación",
        "received_at": "Recibida",
        "registered_at": "Registrada",
        "registered_by": "Registrada por",
        "concept": "Concepto",
        "aeat_expense_concept_code": "Concepto de gasto AEAT (propuesto)",
        "expense_deductible_amount": "Gasto deducible",
        "total_amount": "Total",
        "fiscal_invoice_type": "Tipo fiscal",
        "tax_treatment": "Tratamiento fiscal",
        "special_regime_key": "Régimen especial",
        "documents": "Documentos",
        "extraction_action": "Extracción",
        "tax_breakdowns": "Desgloses IVA",
        "snapshot_schema_version": "Versión snapshot",
        "snapshot_hash": "Hash snapshot",
        "registration_action": "Registro",
    }
    column_formatters = {
        "registration_action": _format_supplier_invoice_registration,
        "snapshot_hash": _format_supplier_invoice_hash,
        "documents": _format_supplier_invoice_documents,
        "extraction_action": _format_supplier_invoice_extraction,
    }
    column_formatters_detail = column_formatters
    form_columns = [
        "supplier_legal_name",
        "supplier_tax_id",
        "supplier_country_code",
        "supplier_tax_id_type",
        "supplier_invoice_number",
        "issue_date",
        "operation_date",
        "concept",
        "aeat_expense_concept_code",
        "expense_deductible_amount",
        "currency",
        "total_amount",
        "fiscal_invoice_type",
        "tax_treatment",
        "special_regime_key",
        "status",
        "source",
    ]
    form_excluded_columns = [
        "reception_number",
        "received_at",
        "registered_at",
        "registered_by",
        "fiscal_snapshot",
        "snapshot_schema_version",
        "snapshot_hash",
    ]
    form_overrides = {
        "issue_date": DateField,
        "operation_date": DateField,
        "aeat_expense_concept_code": SelectField,
        "expense_deductible_amount": DecimalField,
        "status": SelectField,
    }
    form_args = {
        "issue_date": {
            "format": "%Y-%m-%d",
            "validators": [validators.Optional()],
            "render_kw": {
                "placeholder": "YYYY-MM-DD",
            },
        },
        "operation_date": {
            "format": "%Y-%m-%d",
            "validators": [validators.Optional()],
            "render_kw": {
                "placeholder": "YYYY-MM-DD",
            },
            "description": (
                "Al aplicar una extracción se propone la fecha de expedición. "
                "Puedes corregirla antes de registrar."
            ),
        },
        "aeat_expense_concept_code": {
            "label": "Concepto de gasto AEAT (propuesto)",
            "choices": [
                ("", "Selecciona un concepto"),
                ("G01", "G01"),
                ("G03", "G03"),
            ],
            "validators": [validators.Optional()],
            "description": "Propuesto según el NIF del proveedor. Puedes corregirlo antes de registrar.",
        },
        "expense_deductible_amount": {
            "places": 2,
            "rounding": None,
            "validators": [validators.Optional()],
        },
        "status": {
            "choices": [
                (SupplierInvoice.STATUS_DRAFT, "Borrador"),
                (SupplierInvoice.STATUS_NEEDS_REVIEW, "Revisar"),
                (SupplierInvoice.STATUS_CANCELLED, "Cancelada"),
            ]
        }
    }

    def create_form(self, obj=None):
        form = super().create_form(obj)
        self._prefill_expense_classification(form, obj)
        return form

    def edit_form(self, obj=None):
        form = super().edit_form(obj)
        self._prefill_expense_classification(form, obj)
        return form

    @staticmethod
    def _prefill_expense_classification(form, supplier_invoice):
        if supplier_invoice is None:
            return
        if not supplier_invoice.aeat_expense_concept_code:
            form.aeat_expense_concept_code.data = propose_aeat_expense_concept_code(
                supplier_invoice.supplier_tax_id
            )
        if supplier_invoice.expense_deductible_amount is None:
            proposal = propose_expense_deductible_amount(supplier_invoice.tax_breakdowns)
            if proposal is not None:
                form.expense_deductible_amount.data = proposal

    @expose("/edit/", methods=("GET", "POST"))
    def edit_view(self):
        supplier_invoice = self.get_one(request.args.get("id"))
        if supplier_invoice and supplier_invoice.status == SupplierInvoice.STATUS_REGISTERED:
            flash("Una factura recibida registrada no puede editarse.", "error")
            return redirect(self.get_url(".details_view", id=supplier_invoice.id))
        return super().edit_view()

    def on_model_change(self, form, model, is_created):
        if model.status == SupplierInvoice.STATUS_REGISTERED:
            raise ValueError("Las facturas recibidas solo se registran mediante la acción de confirmación.")
        if is_created and model.status != SupplierInvoice.STATUS_DRAFT:
            raise ValueError("Una factura recibida nueva debe crearse como borrador.")
        apply_supplier_invoice_expense_classification_defaults(model)

    def delete_model(self, model):
        if model.status == SupplierInvoice.STATUS_REGISTERED:
            flash("Una factura recibida registrada no puede borrarse.", "error")
            return False
        return super().delete_model(model)

    @expose("/upload-and-process/", methods=["GET", "POST"])
    def upload_and_process(self):
        if request.method == "GET":
            return self.render(
                "admin/supplier_invoice_upload_and_process.html",
                csrf_token=_issue_supplier_document_upload_csrf_token(),
                submission_token=_issue_supplier_document_upload_and_process_token(),
                action_url=self.get_url(".upload_and_process"),
                cancel_url=self.get_url(".index_view"),
            )

        if not _valid_supplier_document_upload_csrf_token(request.form.get("csrf_token")):
            flash("La sesiÃ³n del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(request.url)
        if not _consume_supplier_document_upload_and_process_token(
            request.form.get("submission_token")
        ):
            flash("Esta subida ya se ha procesado. Vuelve a abrir el formulario para reintentarlo.", "error")
            return redirect(self.get_url(".upload_and_process"))

        actor = request.authorization.username if request.authorization else None
        upload_result = None
        extraction_result = None
        try:
            supplier_invoice = SupplierInvoice(status=SupplierInvoice.STATUS_DRAFT, source="manual")
            self.session.add(supplier_invoice)
            self.session.flush()
            upload_result = upload_supplier_invoice_document(
                request.files.get("document"),
                supplier_invoice=supplier_invoice,
                actor=actor,
                db_session=self.session,
                allowed_mime_types={"application/pdf"},
            )
            extraction_result = run_supplier_invoice_extraction(
                upload_result.document,
                provider=get_supplier_invoice_extraction_provider(current_app),
                db_session=self.session,
            )
            self.session.commit()
        except SupplierInvoiceDocumentValidationError as error:
            self.session.rollback()
            flash(str(error), "error")
            return redirect(self.get_url(".upload_and_process"))
        except SupplierInvoiceDocumentPersistenceError:
            self.session.rollback()
            current_app.logger.warning("Supplier document metadata persistence failed")
            flash("No se ha podido guardar la referencia del documento.", "error")
            return redirect(self.get_url(".upload_and_process"))
        except SupplierInvoiceDocumentStorageConfigurationError:
            self.session.rollback()
            current_app.logger.warning("Supplier document storage configuration is missing")
            flash("El almacenamiento privado de documentos no estÃ¡ configurado.", "error")
            return redirect(self.get_url(".upload_and_process"))
        except (SupplierInvoiceDocumentStorageOperationError, SupplierInvoiceDocumentError):
            self.session.rollback()
            current_app.logger.warning("Supplier document upload failed")
            flash("No se ha podido subir el documento privado.", "error")
            return redirect(self.get_url(".upload_and_process"))
        except SupplierInvoiceExtractionEligibilityError as error:
            self.session.rollback()
            if upload_result:
                _cleanup_supplier_document_after_commit_failure(upload_result.document.storage_key)
            flash(str(error), "error")
            return redirect(self.get_url(".upload_and_process"))
        except SupplierInvoiceExtractionError:
            self.session.rollback()
            if upload_result:
                _cleanup_supplier_document_after_commit_failure(upload_result.document.storage_key)
            current_app.logger.warning("Supplier document extraction rejected after upload")
            flash("No se ha podido extraer una propuesta del documento.", "error")
            return redirect(self.get_url(".upload_and_process"))
        except Exception:
            self.session.rollback()
            if upload_result:
                _cleanup_supplier_document_after_commit_failure(upload_result.document.storage_key)
            current_app.logger.exception("Unexpected supplier document upload-and-process failure")
            flash("No se ha podido subir y procesar el documento.", "error")
            return redirect(self.get_url(".upload_and_process"))

        if upload_result.duplicate_count:
            flash(
                "Se ha detectado un documento con el mismo hash. Revisa si es un duplicado antes de registrarlo.",
                "warning",
            )
        if extraction_result.succeeded:
            flash("Propuesta de extracciÃ³n creada. RevÃ­sala antes de aplicarla.", "success")
        else:
            flash("No se ha podido extraer una propuesta del documento.", "error")
        return redirect(self.get_url(".review_extraction", extraction_id=extraction_result.extraction.id))

    @expose("/upload-document/", methods=["GET", "POST"])
    def upload_document(self):
        supplier_invoice_id = request.values.get("supplier_invoice_id", type=int)
        supplier_invoice = (
            self.session.get(SupplierInvoice, supplier_invoice_id)
            if supplier_invoice_id
            else None
        )
        if supplier_invoice_id and not supplier_invoice:
            flash("Factura recibida no encontrada.", "error")
            return redirect(self.get_url(".index_view"))
        if supplier_invoice and supplier_invoice.status == SupplierInvoice.STATUS_REGISTERED:
            flash("No se pueden añadir documentos a una factura recibida registrada.", "error")
            return redirect(self.get_url(".details_view", id=supplier_invoice.id))

        if request.method == "GET":
            return self.render(
                "admin/supplier_invoice_document_upload.html",
                supplier_invoice=supplier_invoice,
                csrf_token=_issue_supplier_document_upload_csrf_token(),
                action_url=self.get_url(
                    ".upload_document",
                    supplier_invoice_id=supplier_invoice.id if supplier_invoice else None,
                ),
                cancel_url=(
                    self.get_url(".details_view", id=supplier_invoice.id)
                    if supplier_invoice
                    else self.get_url(".index_view")
                ),
            )

        if not _valid_supplier_document_upload_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(request.url)

        actor = request.authorization.username if request.authorization else None
        result = None
        try:
            result = upload_supplier_invoice_document(
                request.files.get("document"),
                supplier_invoice=supplier_invoice,
                actor=actor,
                db_session=self.session,
            )
            self.session.commit()
        except SupplierInvoiceDocumentValidationError as error:
            self.session.rollback()
            flash(str(error), "error")
            return redirect(request.url)
        except SupplierInvoiceDocumentImmutabilityError as error:
            self.session.rollback()
            flash(str(error), "error")
            return redirect(request.url)
        except SupplierInvoiceDocumentPersistenceError:
            self.session.rollback()
            current_app.logger.warning("Supplier document metadata persistence failed")
            flash("No se ha podido guardar la referencia del documento.", "error")
            return redirect(request.url)
        except SupplierInvoiceDocumentStorageConfigurationError:
            self.session.rollback()
            current_app.logger.warning("Supplier document storage configuration is missing")
            flash("El almacenamiento privado de documentos no está configurado.", "error")
            return redirect(request.url)
        except (SupplierInvoiceDocumentStorageOperationError, SupplierInvoiceDocumentError):
            self.session.rollback()
            current_app.logger.warning("Supplier document upload failed")
            flash("No se ha podido subir el documento privado.", "error")
            return redirect(request.url)
        except Exception:
            self.session.rollback()
            if result:
                _cleanup_supplier_document_after_commit_failure(result.document.storage_key)
            current_app.logger.exception("Unexpected supplier document upload failure")
            flash("No se ha podido subir el documento privado.", "error")
            return redirect(request.url)

        if result.duplicate_count:
            flash(
                "Se ha detectado un documento con el mismo hash. Revisa si es un duplicado antes de registrarlo.",
                "warning",
            )
        else:
            flash("Documento privado subido correctamente.", "success")
        if supplier_invoice:
            return redirect(self.get_url(".details_view", id=supplier_invoice.id))
        return redirect(self.get_url(".index_view"))

    @expose("/download-document/<int:document_id>", methods=["GET"])
    def download_document(self, document_id):
        document = self.session.get(SupplierInvoiceDocument, document_id)
        if not document:
            flash("Documento recibido no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        try:
            storage = get_supplier_invoice_document_storage(current_app)
            content = storage.get_document(storage_key=document.storage_key)
        except SupplierInvoiceDocumentStorageConfigurationError:
            current_app.logger.warning("Supplier document storage configuration is missing")
            flash("El almacenamiento privado de documentos no está configurado.", "error")
            return redirect(_supplier_document_redirect_url(self, document))
        except SupplierInvoiceDocumentStorageOperationError:
            current_app.logger.warning("Supplier document download failed document_id=%s", document.id)
            flash("No se ha podido descargar el documento privado.", "error")
            return redirect(_supplier_document_redirect_url(self, document))

        response = send_file(
            BytesIO(content),
            mimetype=document.mime_type,
            as_attachment=True,
            download_name=document.original_filename,
            max_age=0,
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @expose("/delete-document/<int:document_id>", methods=["GET", "POST"])
    def delete_document(self, document_id):
        document = self.session.get(SupplierInvoiceDocument, document_id)
        if not document:
            flash("Documento recibido no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        redirect_url = _supplier_document_redirect_url(self, document)
        if not can_delete_supplier_invoice_document(document):
            flash("Este documento no se puede eliminar desde su estado actual.", "error")
            return redirect(redirect_url)

        if request.method == "GET":
            return self.render(
                "admin/supplier_invoice_document_delete_confirm.html",
                document=document,
                csrf_token=_issue_supplier_document_upload_csrf_token(),
                action_url=self.get_url(".delete_document", document_id=document.id),
                cancel_url=redirect_url,
            )

        if not _valid_supplier_document_upload_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(request.url)
        if request.form.get("confirm_delete") != "1":
            flash("Confirma la eliminación del documento para continuar.", "error")
            return redirect(request.url)

        try:
            delete_supplier_invoice_document(document, db_session=self.session)
        except SupplierInvoiceDocumentDeletionBlockedError as error:
            flash(str(error), "error")
        except SupplierInvoiceDocumentDeletionStorageError as error:
            current_app.logger.warning("Supplier document deletion failed document_id=%s", document_id)
            flash(str(error), "error")
        except (SupplierInvoiceDocumentDeletionPersistenceError, SupplierInvoiceDocumentDeletionError):
            current_app.logger.warning("Supplier document deletion persistence failed document_id=%s", document_id)
            flash("No se ha podido completar la eliminación del documento. Puedes reintentarlo.", "error")
        except Exception:
            current_app.logger.exception("Unexpected supplier document deletion failure document_id=%s", document_id)
            flash("No se ha podido completar la eliminación del documento. Puedes reintentarlo.", "error")
        else:
            flash("Documento privado eliminado correctamente.", "success")
        return redirect(redirect_url)

    @expose("/extract-document/<int:document_id>", methods=["POST"])
    def extract_document(self, document_id):
        if not _valid_supplier_document_upload_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(request.referrer or self.get_url(".index_view"))
        document = self.session.get(SupplierInvoiceDocument, document_id)
        if not document:
            flash("Documento recibido no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        try:
            result = run_supplier_invoice_extraction(
                document,
                provider=get_supplier_invoice_extraction_provider(current_app),
                db_session=self.session,
            )
            self.session.commit()
        except SupplierInvoiceExtractionEligibilityError as error:
            self.session.rollback()
            flash(str(error), "error")
            return redirect(_supplier_document_redirect_url(self, document))
        except SupplierInvoiceExtractionError:
            self.session.rollback()
            current_app.logger.warning("Supplier document extraction rejected document_id=%s", document.id)
            flash("No se ha podido extraer una propuesta del documento.", "error")
            return redirect(_supplier_document_redirect_url(self, document))
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Unexpected supplier document extraction failure document_id=%s", document.id)
            flash("No se ha podido extraer una propuesta del documento.", "error")
            return redirect(_supplier_document_redirect_url(self, document))

        if result.succeeded:
            flash("Propuesta de extracción creada. Revísala antes de aplicarla.", "success")
        else:
            flash("No se ha podido extraer una propuesta del documento.", "error")
        return redirect(self.get_url(".review_extraction", extraction_id=result.extraction.id))

    @expose("/review-extraction/<int:extraction_id>", methods=["GET"])
    def review_extraction(self, extraction_id):
        extraction = self.session.get(SupplierInvoiceExtraction, extraction_id)
        if not extraction:
            flash("Propuesta de extracción no encontrada.", "error")
            return redirect(self.get_url(".index_view"))
        document = extraction.supplier_invoice_document
        return self.render(
            "admin/supplier_invoice_extraction_review.html",
            extraction=extraction,
            document=document,
            supplier_invoice=document.supplier_invoice,
            csrf_token=_issue_supplier_document_upload_csrf_token(),
            apply_url=self.get_url(".apply_extraction", extraction_id=extraction.id),
            cancel_url=_supplier_document_redirect_url(self, document),
        )

    @expose("/apply-extraction/<int:extraction_id>", methods=["POST"])
    def apply_extraction(self, extraction_id):
        if not _valid_supplier_document_upload_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(request.referrer or self.get_url(".index_view"))
        extraction = self.session.get(SupplierInvoiceExtraction, extraction_id)
        if not extraction:
            flash("Propuesta de extracción no encontrada.", "error")
            return redirect(self.get_url(".index_view"))
        supplier_invoice = extraction.supplier_invoice_document.supplier_invoice
        if not supplier_invoice:
            flash("Asocia el documento a un borrador antes de aplicar la propuesta.", "error")
            return redirect(self.get_url(".review_extraction", extraction_id=extraction.id))
        if request.form.get("confirm_apply") != "1":
            flash("Confirma que has revisado los datos antes de aplicarlos.", "error")
            return redirect(self.get_url(".review_extraction", extraction_id=extraction.id))
        try:
            apply_supplier_invoice_extraction(
                extraction,
                supplier_invoice,
                replace_existing_fields=request.form.get("replace_existing_fields") == "1",
                replace_tax_breakdowns=request.form.get("replace_tax_breakdowns") == "1",
                deductible_tax_amounts=request.form.getlist("deductible_tax_amount"),
                db_session=self.session,
            )
            self.session.commit()
        except SupplierInvoiceExtractionApplyError as error:
            self.session.rollback()
            flash(str(error), "error")
            return redirect(self.get_url(".review_extraction", extraction_id=extraction.id))
        except SupplierInvoiceExtractionError:
            self.session.rollback()
            current_app.logger.warning("Supplier extraction application failed extraction_id=%s", extraction.id)
            flash("No se ha podido aplicar la propuesta al borrador.", "error")
            return redirect(self.get_url(".review_extraction", extraction_id=extraction.id))
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Unexpected supplier extraction application failure extraction_id=%s", extraction.id)
            flash("No se ha podido aplicar la propuesta al borrador.", "error")
            return redirect(self.get_url(".review_extraction", extraction_id=extraction.id))
        flash("Propuesta aplicada al borrador. Revisa y registra la factura manualmente.", "success")
        return redirect(self.get_url(".details_view", id=supplier_invoice.id))

    @expose("/confirm-register/<int:supplier_invoice_id>", methods=["GET", "POST"])
    def confirm_register(self, supplier_invoice_id):
        supplier_invoice = self.session.get(SupplierInvoice, supplier_invoice_id)
        if not supplier_invoice:
            flash("Factura recibida no encontrada.", "error")
            return redirect(self.get_url(".index_view"))
        if supplier_invoice.status == SupplierInvoice.STATUS_REGISTERED:
            flash("La factura recibida ya está registrada.", "info")
            return redirect(self.get_url(".details_view", id=supplier_invoice.id))
        if supplier_invoice.status not in (
            SupplierInvoice.STATUS_DRAFT,
            SupplierInvoice.STATUS_NEEDS_REVIEW,
        ):
            flash("Esta factura recibida no puede registrarse desde su estado actual.", "error")
            return redirect(self.get_url(".details_view", id=supplier_invoice.id))

        duplicates = find_possible_supplier_invoice_duplicates(
            supplier_invoice,
            db_session=self.session,
        )
        if request.method == "GET":
            return self.render(
                "admin/supplier_invoice_register_confirm.html",
                supplier_invoice=supplier_invoice,
                duplicate_count=len(duplicates),
                requires_nonstandard_g01_confirmation=requires_nonstandard_g01_confirmation(
                    supplier_invoice
                ),
                action_url=self.get_url(".confirm_register", supplier_invoice_id=supplier_invoice.id),
                cancel_url=self.get_url(".details_view", id=supplier_invoice.id),
            )

        allow_duplicate = request.form.get("allow_duplicate") == "1"
        allow_nonstandard_g01 = request.form.get("allow_nonstandard_g01") == "1"
        actor = request.authorization.username if request.authorization else None
        try:
            result = register_supplier_invoice(
                supplier_invoice,
                db_session=self.session,
                actor=actor,
                allow_duplicate=allow_duplicate,
                allow_nonstandard_g01=allow_nonstandard_g01,
            )
            self.session.commit()
            message = (
                f"Factura recibida registrada con número de recepción {result.invoice.reception_number}."
                if result.registered
                else "La factura recibida ya estaba registrada."
            )
            flash(message, "success" if result.registered else "info")
        except SupplierInvoiceDuplicateError:
            self.session.rollback()
            flash("Existe una posible factura duplicada. Marca la confirmación explícita para continuar.", "error")
            return redirect(self.get_url(".confirm_register", supplier_invoice_id=supplier_invoice.id))
        except SupplierInvoiceRegistrationValidationError as error:
            self.session.rollback()
            current_app.logger.warning(
                "Supplier invoice registration rejected invoice_id=%s",
                supplier_invoice_id,
            )
            flash(_supplier_invoice_registration_error_message(error), "error")
            return redirect(self.get_url(".details_view", id=supplier_invoice.id))
        except SupplierInvoiceRegistrationError:
            self.session.rollback()
            current_app.logger.warning(
                "Supplier invoice registration failed invoice_id=%s",
                supplier_invoice_id,
                exc_info=True,
            )
            flash("No se ha podido registrar la factura recibida. Revisa sus datos fiscales.", "error")
            return redirect(self.get_url(".details_view", id=supplier_invoice.id))
        except Exception:
            self.session.rollback()
            current_app.logger.exception(
                "Unexpected supplier invoice registration failure invoice_id=%s",
                supplier_invoice_id,
            )
            flash("No se ha podido registrar la factura recibida.", "error")
            return redirect(self.get_url(".details_view", id=supplier_invoice.id))

        return redirect(self.get_url(".details_view", id=supplier_invoice.id))

    @expose("/classify-legacy-expense-aeat/<int:supplier_invoice_id>", methods=["GET", "POST"])
    def classify_legacy_expense_aeat(self, supplier_invoice_id):
        supplier_invoice = self.session.get(SupplierInvoice, supplier_invoice_id)
        if not supplier_invoice:
            flash("Factura recibida no encontrada.", "error")
            return redirect(self.get_url(".index_view"))

        if request.method == "GET":
            if not is_legacy_supplier_invoice_eligible_for_manual_classification(supplier_invoice):
                flash("Esta factura recibida no puede clasificarse mediante el flujo legacy.", "error")
                return redirect(self.get_url(".details_view", id=supplier_invoice.id))
            try:
                details = legacy_supplier_invoice_expense_details(supplier_invoice)
            except LegacySupplierInvoiceExpenseAeatError:
                flash("Esta factura recibida no puede clasificarse mediante el flujo legacy.", "error")
                return redirect(self.get_url(".details_view", id=supplier_invoice.id))
            return self.render(
                "admin/supplier_invoice_legacy_expense_aeat_confirm.html",
                supplier_invoice=supplier_invoice,
                details=details,
                csrf_token=_issue_supplier_document_upload_csrf_token(),
                action_url=self.get_url(
                    ".classify_legacy_expense_aeat",
                    supplier_invoice_id=supplier_invoice.id,
                ),
                cancel_url=self.get_url(".details_view", id=supplier_invoice.id),
            )

        if not _valid_supplier_document_upload_csrf_token(request.form.get("csrf_token")):
            flash("La sesión del formulario ha caducado. Vuelve a intentarlo.", "error")
            return redirect(request.url)
        if request.form.get("confirm_legacy_classification") != "confirmed":
            flash("Confirma la clasificación AEAT legacy antes de continuar.", "error")
            return redirect(request.url)

        try:
            classify_legacy_supplier_invoice_expense_aeat(
                supplier_invoice,
                aeat_expense_concept_code=request.form.get("aeat_expense_concept_code"),
                expense_deductible_amount=request.form.get("expense_deductible_amount"),
                legacy_expense_received_at=request.form.get("legacy_expense_received_at"),
                actor=request.authorization.username if request.authorization else None,
            )
            self.session.commit()
            flash(
                "Clasificación AEAT legacy guardada. El snapshot histórico no se ha modificado.",
                "success",
            )
        except LegacySupplierInvoiceExpenseAeatError as error:
            self.session.rollback()
            current_app.logger.warning(
                "Invalid legacy supplier invoice AEAT classification invoice_id=%s",
                supplier_invoice_id,
            )
            flash(str(error), "error")
        except Exception:
            self.session.rollback()
            current_app.logger.exception(
                "Unexpected legacy supplier invoice AEAT classification invoice_id=%s",
                supplier_invoice_id,
            )
            flash("No se ha podido guardar la clasificación AEAT legacy.", "error")
        return redirect(self.get_url(".details_view", id=supplier_invoice.id))


class ManualInvoiceDraftAdminView(SafeModelView):
    """Admin-only mutable staging area for ordinary, order-independent invoices."""

    can_create = True
    can_edit = True
    can_delete = True
    can_view_details = True
    list_template = "admin/manual_invoice_draft_list.html"
    inline_models = (ManualInvoiceDraftLine,)
    inline_model_form_converter = ManualInvoiceDraftInlineModelConverter
    extra_js = ["/static/admin/manual_invoice_draft.js"]
    column_list = [
        "id", "status", "document_nature", "client_name", "client_tax_id", "issue_date",
        "currency", "issued_invoice", "created_at",
    ]
    column_details_list = [
        "id", "status", "client_name", "client_tax_id", "client_address",
        "client_postal_code", "client_city", "client_province", "client_country_code",
        "client_email", "issue_date", "operation_date", "external_reference",
        "internal_notes", "currency", "document_nature", "original_invoice",
        "external_original_invoice_number", "external_original_issue_date",
        "rectification_reason", "rectification_aeat_type", "lines", "issued_invoice", "issued_at",
        "created_by", "issued_by", "created_at", "updated_at", "issue_action",
    ]
    column_labels = {
        "client_name": "Cliente / razón social",
        "client_tax_id": "NIF/CIF",
        "client_address": "Dirección",
        "client_postal_code": "Código postal",
        "client_city": "Ciudad",
        "client_province": "Provincia",
        "client_country_code": "País",
        "client_email": "Email para enviar la factura",
        "issue_date": "Fecha expedición",
        "operation_date": "Fecha operación",
        "external_reference": "Referencia externa",
        "internal_notes": "Notas internas",
        "document_nature": "Tipo de documento",
        "original_invoice": "Factura original moderna",
        "external_original_invoice_number": "N.º factura original externa",
        "external_original_issue_date": "Fecha factura original externa",
        "rectification_reason": "Motivo de corrección",
        "rectification_aeat_type": "Tipo fiscal AEAT (R1/R4)",
        "issued_invoice": "Factura emitida",
        "lines": "Concepto e IVA",
        "issued_at": "Emitida el",
        "issue_action": "Emisión",
    }
    column_searchable_list = ["client_name", "client_tax_id", "external_reference"]
    column_filters = ["status", "issue_date", "created_at"]
    form_columns = [
        "document_nature",
        "client_name", "client_tax_id", "client_address", "client_postal_code",
        "client_city", "client_province", "client_country_code", "client_email",
        "issue_date", "operation_date", "external_reference", "internal_notes", "currency",
        "original_invoice", "external_original_invoice_number", "external_original_issue_date",
        "rectification_reason", "rectification_aeat_type",
    ]
    form_excluded_columns = ["issuance_key", "issued_invoice", "issued_at", "created_by", "issued_by"]
    form_overrides = {
        "issue_date": DateField,
        "operation_date": DateField,
        "external_original_issue_date": DateField,
        "internal_notes": TextAreaField,
        "document_nature": SelectField,
        "rectification_reason": SelectField,
        "rectification_aeat_type": SelectField,
    }
    form_args = {
        "issue_date": {"format": "%Y-%m-%d", "validators": [validators.Optional()], "render_kw": {"placeholder": "YYYY-MM-DD"}},
        "operation_date": {"format": "%Y-%m-%d", "validators": [validators.Optional()], "render_kw": {"placeholder": "YYYY-MM-DD"}},
        "external_original_issue_date": {"format": "%Y-%m-%d", "validators": [validators.Optional()], "render_kw": {"placeholder": "YYYY-MM-DD"}},
        "client_country_code": {"default": "ES", "render_kw": {"readonly": True}},
        "currency": {"default": "EUR", "render_kw": {"readonly": True}},
        "document_nature": {
            "choices": [
                (ManualInvoiceDraft.NATURE_ORDINARY, "Factura ordinaria"),
                (ManualInvoiceDraft.NATURE_CORRECTIVE, "Factura rectificativa por diferencias"),
            ],
            "default": ManualInvoiceDraft.NATURE_ORDINARY,
        },
        "rectification_reason": {
            "choices": [("", "Selecciona un motivo")] + list(RECTIFICATION_REASON_TEXTS.items()),
            "validators": [validators.Optional()],
        },
        "rectification_aeat_type": {
            "choices": [("", "Selecciona tipo AEAT"), ("R1", "R1"), ("R4", "R4")],
            "validators": [validators.Optional()],
        },
    }
    column_formatters = {
        "document_nature": lambda view, context, model, name: (
            "Rectificativa por diferencias"
            if model.document_nature == ManualInvoiceDraft.NATURE_CORRECTIVE else "Ordinaria"
        ),
        "issue_action": lambda view, context, model, name: (
            Markup(
                f'<a class="btn btn-primary btn-xs" href="{view.get_url(".confirm_issue", draft_id=model.id)}">'
                "CONFIRMAR EMISIÓN</a>"
            ) if model.issue_action else "-"
        ),
    }
    column_formatters_detail = column_formatters

    def on_model_change(self, form, model, is_created):
        if is_created:
            model.status = ManualInvoiceDraft.STATUS_DRAFT
            model.created_by = invoice_admin_actor_from_basic_auth(request.authorization)
        elif model.status != ManualInvoiceDraft.STATUS_DRAFT:
            raise ValueError("Una factura manual emitida no puede editarse.")
        self._normalize_draft_lines(model)

    def _normalize_draft_lines(self, draft):
        lines = []
        for line in list(draft.lines):
            if line in self.session.deleted:
                continue
            has_concept = bool((line.concept or "").strip())
            has_base = line.tax_base is not None
            has_rate = line.tax_rate is not None
            if not (has_concept or has_base or has_rate):
                draft.lines.remove(line)
                continue
            if not (has_concept and has_base and has_rate):
                raise ValueError("Completa concepto, base imponible e IVA de cada línea o elimina la línea vacía.")
            lines.append(line)

        ordered = [line for _, line in sorted(
            enumerate(lines), key=lambda pair: (pair[1].position or 0, pair[0])
        )]
        with self.session.no_autoflush:
            if draft.id is not None:
                self.session.query(ManualInvoiceDraft.id).filter_by(id=draft.id).with_for_update().one()
                max_position = self.session.query(db.func.max(ManualInvoiceDraftLine.position)).filter_by(
                    manual_invoice_draft_id=draft.id
                ).scalar() or 0
            else:
                max_position = 0

        for offset, line in enumerate(lines, start=1):
            line.position = max_position + offset
        self.session.flush()
        for position, line in enumerate(ordered, start=1):
            line.position = position

    @expose("/edit/", methods=("GET", "POST"))
    def edit_view(self):
        draft = self.get_one(request.args.get("id"))
        if draft and draft.status != ManualInvoiceDraft.STATUS_DRAFT:
            flash("Una factura manual emitida no puede editarse.", "error")
            if draft.issued_invoice_id:
                return redirect(url_for("invoices.details_view", id=draft.issued_invoice_id))
            return redirect(self.get_url(".details_view", id=draft.id))
        return super().edit_view()

    def delete_model(self, model):
        if model.status != ManualInvoiceDraft.STATUS_DRAFT:
            flash("Un borrador emitido no puede borrarse.", "error")
            return False
        return super().delete_model(model)

    @expose("/confirm-issue/<int:draft_id>", methods=["GET", "POST"])
    def confirm_issue(self, draft_id):
        draft = self.session.get(ManualInvoiceDraft, draft_id)
        if not draft:
            flash("Borrador de factura manual no encontrado.", "error")
            return redirect(self.get_url(".index_view"))
        if draft.issued_invoice_id:
            flash("Este borrador ya se ha emitido.", "info")
            return redirect(url_for("invoices.details_view", id=draft.issued_invoice_id))
        if draft.status != ManualInvoiceDraft.STATUS_DRAFT:
            flash("Este borrador no está disponible para emitir.", "error")
            return redirect(self.get_url(".details_view", id=draft.id))

        if request.method == "GET":
            try:
                original_invoice = (
                    self.session.get(Invoices, draft.original_invoice_id)
                    if draft.original_invoice_id is not None else None
                )
                preview = build_manual_invoice_snapshot(
                    draft,
                    build_invoice_issuer_from_config(),
                    issue_date=draft.issue_date,
                    actor=invoice_admin_actor_from_basic_auth(request.authorization),
                    original_invoice=original_invoice,
                )
            except Exception as exc:
                flash(f"El borrador no está listo para emitir: {exc}", "error")
                return redirect(self.get_url(".details_view", id=draft.id))
            return self.render(
                "admin/manual_invoice_draft_confirm.html",
                draft=draft,
                snapshot=preview,
                action_url=self.get_url(".confirm_issue", draft_id=draft.id),
                cancel_url=self.get_url(".details_view", id=draft.id),
            )

        if request.form.get("confirm_issue") != "confirmed":
            flash("Confirma la emisión fiscal para continuar.", "error")
            return redirect(self.get_url(".confirm_issue", draft_id=draft.id))
        try:
            result = issue_manual_invoice(
                db_session=self.session,
                draft_id=draft.id,
                issuer=build_invoice_issuer_from_config(),
                actor=invoice_admin_actor_from_basic_auth(request.authorization),
            )
        except (InvoiceIssueError, InvoiceSnapshotValidationError, InvoiceNumberError, IntegrityError) as exc:
            self.session.rollback()
            current_app.logger.warning("Manual invoice issuance rejected draft_id=%s", draft.id)
            flash(f"No se ha podido emitir la factura manual: {exc}", "error")
            return redirect(self.get_url(".details_view", id=draft.id))
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Unexpected manual invoice issuance error draft_id=%s", draft.id)
            flash("No se ha podido emitir la factura manual.", "error")
            return redirect(self.get_url(".details_view", id=draft.id))

        flash(
            f"Factura manual {result.invoice_number} emitida correctamente."
            if result.created else f"La factura manual {result.invoice_number} ya estaba emitida.",
            "success" if result.created else "info",
        )
        return redirect(url_for("invoices.details_view", id=result.invoice.id))


class InvoiceAdminView(SafeModelView):
    can_create = False
    can_edit = False
    can_delete = False
    can_view_details = True

    column_list = [
        'id',
        'invoice_number',
        'invoice_type',
        'rectification_aeat_type',
        'rectification_aeat_classified_at',
        'rectification_aeat_classified_by',
        'order_id',
        'client_name',
        'client_cif',
        'client_phone',
        'amount',
        'created_at',
        'issued_at',
        'pdf_path',
        'accounting_entries',
        'email_status',
        'invoice_snapshot_schema_version',
    ]
    column_details_list = [
        'id',
        'invoice_number',
        'invoice_type',
        'rectification_aeat_type',
        'rectification_aeat_classified_at',
        'rectification_aeat_classified_by',
        'order_id',
        'client_name',
        'client_address',
        'client_cif',
        'client_phone',
        'amount',
        'created_at',
        'issued_at',
        'pdf_path',
        'accounting_entries',
        'email_status',
        'verifactu_records',
        'invoice_snapshot_schema_version',
    ]
    column_searchable_list = [
        'invoice_number',
        'client_name',
        'client_cif',
    ]
    column_filters = [
        'invoice_type',
        'email_status',
        'created_at',
        'issued_at',
        'invoice_snapshot_schema_version',
    ]
    column_sortable_list = [
        'id',
        'invoice_number',
        'invoice_type',
        'order_id',
        'client_name',
        'client_cif',
        'amount',
        'created_at',
        'issued_at',
        'email_status',
        'invoice_snapshot_schema_version',
    ]
    column_labels = {
        'id': 'ID',
        'invoice_number': 'N.º factura',
        'invoice_type': 'Tipo',
        'rectification_aeat_type': 'Tipo fiscal AEAT',
        'rectification_aeat_classified_at': 'Clasificada AEAT el',
        'rectification_aeat_classified_by': 'Clasificada AEAT por',
        'order_id': 'Pedido',
        'client_name': 'Cliente',
        'client_cif': 'NIF/CIF',
        'client_phone': 'Teléfono',
        'amount': 'Total',
        'created_at': 'Creada',
        'issued_at': 'Emitida',
        'pdf_path': 'PDF',
        'accounting_entries': 'Contabilidad',
        'email_status': 'Email',
        'verifactu_records': 'VeriFactu',
        'invoice_snapshot_schema_version': 'Versión snapshot',
    }
    column_formatters = {
        'invoice_number': _format_admin_invoice_value,
        'order_id': _format_admin_invoice_value,
        'client_name': _format_admin_invoice_value,
        'client_cif': _format_admin_invoice_value,
        'client_phone': _format_admin_invoice_value,
        'amount': _format_admin_invoice_amount,
        'created_at': _format_admin_invoice_datetime,
        'issued_at': _format_admin_invoice_datetime,
        'invoice_type': _format_admin_invoice_value,
        'rectification_aeat_type': _format_admin_invoice_value,
        'rectification_aeat_classified_at': _format_admin_invoice_datetime,
        'rectification_aeat_classified_by': _format_admin_invoice_value,
        'pdf_path': _format_admin_invoice_pdf_available,
        'accounting_entries': _format_admin_invoice_accounting_status,
        'email_status': _format_admin_invoice_value,
        'invoice_snapshot_schema_version': _format_admin_invoice_value,
    }
    column_formatters_detail = {
        **column_formatters,
        'invoice_type': _format_admin_invoice_type_detail,
        'pdf_path': _format_admin_invoice_pdf_detail,
        'accounting_entries': _format_admin_invoice_accounting_detail,
        'email_status': _format_admin_invoice_email_detail,
        'verifactu_records': _format_admin_invoice_verifactu_detail,
    }

    column_default_sort = ('created_at', True)

    @expose('/download-pdf/<int:invoice_id>')
    def download_pdf(self, invoice_id):
        invoice = self.session.get(Invoices, invoice_id)
        if not invoice:
            return Response('Factura no encontrada.', status=404)

        try:
            resolved_pdf = resolve_invoice_pdf_download(
                invoice,
                current_app.config.get("INVOICE_FOLDER"),
            )
            return send_file(
                resolved_pdf.file_path,
                as_attachment=True,
                download_name=resolved_pdf.download_name,
                mimetype='application/pdf',
            )
        except InvoicePdfDownloadUnavailable:
            return Response('PDF no disponible.', status=404)
        except InvoicePdfDownloadFileMissing:
            return Response('Archivo PDF no encontrado.', status=404)
        except InvoicePdfDownloadInvalidPath:
            return Response('Ruta de PDF no válida.', status=400)
        except Exception:
            current_app.logger.exception(
                "Unexpected Flask Admin invoice PDF download error for invoice %s",
                invoice_id,
            )
            return Response('No se ha podido descargar la factura.', status=500)

    @expose('/issue-total-rectification/<int:invoice_id>', methods=['GET', 'POST'])
    def issue_total_rectification(self, invoice_id):
        invoice = self.session.get(Invoices, invoice_id)
        if not invoice:
            flash('Factura no encontrada.', 'error')
            return redirect(self.get_url(".index_view"))

        if not _invoice_supports_total_rectification(invoice):
            flash('Esta factura no puede rectificarse desde administraci\u00f3n.', 'error')
            return redirect(self.get_url(".details_view", id=invoice.id))

        existing = _find_invoice_corrective_invoice(self, invoice)
        if request.method == 'GET':
            if existing is not None:
                flash(f'La factura ya tiene la rectificativa {existing.invoice_number}.', 'info')
                return redirect(self.get_url(".details_view", id=existing.id))
            return self.render(
                'admin/invoice_rectification_confirm.html',
                invoice=invoice,
                reason_choices=sorted(RECTIFICATION_REASON_TEXTS.items()),
                aeat_type_choices=sorted(SUPPORTED_TOTAL_RECTIFICATION_AEAT_TYPES),
                action_url=self.get_url(".issue_total_rectification", invoice_id=invoice.id),
                cancel_url=self.get_url(".details_view", id=invoice.id),
            )

        if request.form.get('rectification_scope') not in (None, '', 'total'):
            flash('La rectificaci\u00f3n parcial todav\u00eda no est\u00e1 soportada.', 'error')
            return redirect(self.get_url(".issue_total_rectification", invoice_id=invoice.id))

        reason = (request.form.get('rectification_reason') or '').strip()
        if reason not in RECTIFICATION_REASON_TEXTS:
            flash('Selecciona un motivo v\u00e1lido para la rectificaci\u00f3n.', 'error')
            return redirect(self.get_url(".issue_total_rectification", invoice_id=invoice.id))

        aeat_type = (request.form.get('rectification_aeat_type') or '').strip()
        if aeat_type not in SUPPORTED_TOTAL_RECTIFICATION_AEAT_TYPES:
            flash('Selecciona un tipo fiscal AEAT válido para la rectificación.', 'error')
            return redirect(self.get_url(".issue_total_rectification", invoice_id=invoice.id))

        if existing is not None:
            if _is_matching_admin_total_rectification(existing, reason, aeat_type):
                flash(f'La factura ya tiene la rectificativa {existing.invoice_number}.', 'info')
                return redirect(self.get_url(".details_view", id=existing.id))
            flash('La factura ya tiene una rectificativa incompatible.', 'error')
            return redirect(self.get_url(".details_view", id=invoice.id))

        try:
            result = issue_total_rectification_for_invoice(
                db_session=self.session,
                original_invoice_id=invoice.id,
                rectification_type='differences',
                rectification_reason=reason,
                rectification_aeat_type=aeat_type,
                rectification_scope='total',
                source='manual',
                actor=invoice_admin_actor_from_basic_auth(request.authorization),
            )
            flash(
                _admin_total_rectification_success_message(result),
                'success' if result.created else 'info',
            )
            return redirect(self.get_url(".details_view", id=result.invoice.id))
        except (InvoiceIssueError, InvoiceSnapshotValidationError, InvoiceNumberError, IntegrityError):
            self.session.rollback()
            current_app.logger.warning(
                "Invalid Flask Admin total rectification request for invoice %s",
                invoice_id,
                exc_info=True,
            )
            flash('No se ha podido emitir la rectificativa total para esta factura.', 'error')
        except Exception:
            self.session.rollback()
            current_app.logger.exception(
                "Unexpected Flask Admin total rectification error for invoice %s",
                invoice_id,
            )
            flash('No se ha podido emitir la rectificativa total.', 'error')

        return redirect(self.get_url(".details_view", id=invoice.id))

    @expose('/classify-legacy-rectification-aeat/<int:invoice_id>', methods=['GET', 'POST'])
    def classify_legacy_rectification_aeat(self, invoice_id):
        invoice = self.session.get(Invoices, invoice_id)
        if not invoice:
            flash('Factura no encontrada.', 'error')
            return redirect(self.get_url('.index_view'))

        if request.method == 'GET':
            if not is_legacy_rectification_eligible_for_manual_classification(invoice):
                flash('Esta rectificativa no puede clasificarse mediante el flujo legacy.', 'error')
                return redirect(self.get_url('.details_view', id=invoice.id))
            try:
                details = legacy_rectification_details(invoice)
            except LegacyRectificationAeatClassificationError:
                flash('Esta rectificativa no puede clasificarse mediante el flujo legacy.', 'error')
                return redirect(self.get_url('.details_view', id=invoice.id))
            return self.render(
                'admin/invoice_legacy_rectification_aeat_confirm.html',
                invoice=invoice,
                details=details,
                existing_aeat_type=getattr(invoice, 'rectification_aeat_type', None),
                aeat_type_choices=sorted(SUPPORTED_LEGACY_AEAT_TYPES),
                action_url=self.get_url('.classify_legacy_rectification_aeat', invoice_id=invoice.id),
                cancel_url=self.get_url('.details_view', id=invoice.id),
            )

        aeat_type = (request.form.get('rectification_aeat_type') or '').strip()
        if aeat_type not in SUPPORTED_LEGACY_AEAT_TYPES:
            flash('Selecciona R1 o R4 para la clasificación AEAT legacy.', 'error')
            return redirect(self.get_url('.classify_legacy_rectification_aeat', invoice_id=invoice.id))
        if request.form.get('confirm_legacy_classification') != 'confirmed':
            flash('Confirma la clasificación AEAT legacy antes de continuar.', 'error')
            return redirect(self.get_url('.classify_legacy_rectification_aeat', invoice_id=invoice.id))

        try:
            classify_legacy_total_rectification_aeat(
                invoice,
                aeat_type=aeat_type,
                actor=invoice_admin_actor_from_basic_auth(request.authorization),
            )
            self.session.commit()
            flash('Clasificación AEAT legacy guardada. El snapshot histórico no se ha modificado.', 'success')
        except LegacyRectificationAeatClassificationError as exc:
            self.session.rollback()
            current_app.logger.warning('Invalid legacy rectification AEAT classification for invoice %s', invoice_id)
            flash(str(exc), 'error')
        except Exception:
            self.session.rollback()
            current_app.logger.exception('Unexpected legacy rectification AEAT classification error for invoice %s', invoice_id)
            flash('No se ha podido guardar la clasificación AEAT legacy.', 'error')
        return redirect(self.get_url('.details_view', id=invoice.id))

    @expose('/generate-pdf/<int:invoice_id>', methods=['POST'])
    def generate_pdf(self, invoice_id):
        invoice = self.session.get(Invoices, invoice_id)
        if not invoice:
            flash('Factura no encontrada.', 'error')
            return redirect(self.get_url(".index_view"))

        regenerate = bool(invoice.pdf_path)
        previous_pdf_path = invoice.pdf_path

        try:
            result = generate_invoice_pdf(
                invoice,
                regenerate=regenerate,
            )
            self.session.commit()
            flash(
                _admin_invoice_pdf_success_message(
                    regenerate=regenerate,
                    previous_pdf_path=previous_pdf_path,
                    result=result,
                ),
                'success',
            )
        except InvoicePdfSnapshotMissing:
            self.session.rollback()
            if not getattr(invoice, "invoice_number", None):
                flash('La factura todavía no está emitida.', 'error')
            else:
                flash('La factura no dispone de un snapshot fiscal válido.', 'error')
        except InvoicePdfIntegrityError:
            self.session.rollback()
            flash('No se puede generar el PDF porque la integridad fiscal no es válida.', 'error')
        except InvoicePdfUnsupportedSchema:
            self.session.rollback()
            flash('La versión del snapshot fiscal no está soportada.', 'error')
        except InvoicePdfWriteError as exc:
            self.session.rollback()
            if "sobrescribir" in str(exc).lower():
                flash('No se puede sobrescribir un PDF que no está asociado a esta factura.', 'error')
            else:
                flash('No se pudo generar el PDF.', 'error')
        except Exception:
            self.session.rollback()
            current_app.logger.exception(
                "Unexpected Flask Admin invoice PDF generation error for invoice %s",
                invoice_id,
            )
            flash('No se pudo generar el PDF.', 'error')

        return redirect(self.get_url(".details_view", id=invoice.id))

    @expose('/send-email/<int:invoice_id>', methods=['POST'])
    def send_invoice_email(self, invoice_id):
        invoice = self.session.get(Invoices, invoice_id)
        if not invoice:
            flash('Factura no encontrada.', 'error')
            return redirect(self.get_url(".index_view"))

        if _admin_invoice_action_has_unexpected_payload():
            flash('Esta acción no acepta datos de email desde el navegador.', 'error')
            return redirect(self.get_url(".details_view", id=invoice.id))

        if not invoice.invoice_number or not invoice.issued_at:
            flash('La factura debe estar emitida antes de enviarse por email.', 'error')
            return redirect(self.get_url(".details_view", id=invoice.id))

        if not invoice.pdf_path:
            flash('No existe PDF.', 'error')
            return redirect(self.get_url(".details_view", id=invoice.id))

        attempts_before = int(invoice.email_attempts or 0)

        try:
            adapter = FlaskMailInvoiceAdapter(mail)
            send_invoice_email_v2(
                invoice,
                mailer=adapter,
                invoice_folder=current_app.config.get("INVOICE_FOLDER"),
                allow_resend=True,
            )
            self.session.commit()
            flash('Factura enviada correctamente.', 'success')
        except InvoiceEmailRecipientMissing:
            self.session.rollback()
            flash('No existe email del cliente.', 'error')
        except InvoiceEmailPdfMissing:
            self.session.rollback()
            flash('No existe PDF.', 'error')
        except (InvoiceEmailSendError, FlaskMailInvoiceAdapterError):
            self.session.rollback()
            current_app.logger.exception(
                "Flask Admin invoice email SMTP error for invoice %s",
                invoice_id,
            )
            try:
                _persist_admin_invoice_email_failure(self.session, invoice_id, attempts_before)
            except Exception:
                self.session.rollback()
                current_app.logger.exception(
                    "Could not persist Flask Admin invoice email failure for invoice %s",
                    invoice_id,
                )
            flash('Error SMTP.', 'error')
        except InvoiceEmailSnapshotMissing:
            self.session.rollback()
            flash('La factura no contiene los datos necesarios para enviar el email.', 'error')
        except InvoiceEmailUnsupportedSchema:
            self.session.rollback()
            flash('La versión del snapshot fiscal no está soportada para email.', 'error')
        except InvoiceEmailIntegrityError:
            self.session.rollback()
            flash('No se puede enviar el email porque la integridad fiscal no coincide.', 'error')
        except Exception:
            self.session.rollback()
            current_app.logger.exception(
                "Unexpected Flask Admin invoice email error for invoice %s",
                invoice_id,
            )
            flash('No se ha podido enviar la factura por email.', 'error')

        return redirect(self.get_url(".details_view", id=invoice.id))

    @expose('/record-accounting/<int:invoice_id>', methods=['POST'])
    def record_accounting(self, invoice_id):
        invoice = self.session.get(Invoices, invoice_id)
        if not invoice:
            flash('Factura no encontrada.', 'error')
            return redirect(self.get_url(".index_view"))

        if _admin_invoice_action_has_unexpected_payload():
            flash('Esta acción no acepta datos contables desde el navegador.', 'error')
            return redirect(self.get_url(".details_view", id=invoice.id))

        try:
            existing_entry = _find_invoice_sale_accounting_entry(self, invoice)
            create_accounting_entry(invoice, db_session=self.session)
            self.session.commit()
            flash(
                _admin_invoice_accounting_success_message(
                    already_existed=existing_entry is not None,
                ),
                'success',
            )
        except AccountingEntryValidationError:
            self.session.rollback()
            current_app.logger.warning(
                "Invalid Flask Admin accounting entry request for invoice %s",
                invoice_id,
            )
            flash('La factura no contiene los datos necesarios para registrar contabilidad.', 'error')
        except AccountingEntryUnsupportedSchema:
            self.session.rollback()
            current_app.logger.warning(
                "Unsupported Flask Admin accounting snapshot schema for invoice %s",
                invoice_id,
            )
            flash('La versión del snapshot fiscal no es compatible con contabilidad.', 'error')
        except AccountingEntryIntegrityError:
            self.session.rollback()
            current_app.logger.warning(
                "Flask Admin accounting snapshot hash mismatch for invoice %s",
                invoice_id,
            )
            flash('No se puede registrar contabilidad porque la integridad fiscal no coincide.', 'error')
        except IntegrityError:
            self.session.rollback()
            current_app.logger.exception(
                "Flask Admin accounting entry conflict for invoice %s",
                invoice_id,
            )
            flash('Ya existe un registro contable para esta factura.', 'error')
        except Exception:
            self.session.rollback()
            current_app.logger.exception(
                "Unexpected Flask Admin accounting entry error for invoice %s",
                invoice_id,
            )
            flash('No se ha podido registrar contabilidad.', 'error')

        return redirect(self.get_url(".details_view", id=invoice.id))

    @expose('/generate-verifactu-record/<int:invoice_id>', methods=['POST'])
    def generate_verifactu_record(self, invoice_id):
        invoice = self.session.get(Invoices, invoice_id)
        if not invoice:
            flash('Factura no encontrada.', 'error')
            return redirect(self.get_url(".index_view"))

        if _admin_invoice_action_has_unexpected_payload():
            flash('Esta acción no acepta datos VeriFactu desde el navegador.', 'error')
            return redirect(self.get_url(".details_view", id=invoice.id))

        try:
            result = create_verifactu_registration_record(
                invoice,
                db_session=self.session,
                system_id=current_app.config.get("VERIFACTU_SYSTEM_ID"),
                software_name=current_app.config.get("VERIFACTU_SYSTEM_NAME"),
                software_version=current_app.config.get("VERIFACTU_SYSTEM_VERSION"),
            )
            self.session.commit()
            if result.created:
                flash('Registro VeriFactu generado correctamente.', 'success')
            else:
                flash('La factura ya tiene un registro VeriFactu generado.', 'success')
        except VeriFactuRecordUnsupportedSchema:
            self.session.rollback()
            flash('La versión del snapshot fiscal no está soportada para VeriFactu.', 'error')
        except VeriFactuRecordIntegrityError:
            self.session.rollback()
            flash('No se puede generar VeriFactu porque la integridad fiscal no coincide.', 'error')
        except VeriFactuRecordValidationError as exc:
            self.session.rollback()
            current_app.logger.warning("Invalid Flask Admin VeriFactu record request for invoice %s: %s", invoice_id, exc)
            flash(f'No se puede generar el registro VeriFactu: {exc}', 'error')
        except IntegrityError:
            self.session.rollback()
            current_app.logger.exception("Flask Admin VeriFactu record conflict for invoice %s", invoice_id)
            flash('La factura ya tiene un registro VeriFactu o se está creando en otra operación.', 'error')
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Unexpected Flask Admin VeriFactu record generation error for invoice %s", invoice_id)
            flash('No se ha podido generar el registro VeriFactu.', 'error')

        return redirect(self.get_url(".details_view", id=invoice.id))

    @expose('/export-accounting')
    def export_accounting(self):
        entries = (
            self.session.query(AccountingEntry)
            .filter_by(entry_type=AccountingEntry.ENTRY_TYPE_SALE)
            .order_by(
                AccountingEntry.invoice_date.asc(),
                AccountingEntry.invoice_number.asc(),
                AccountingEntry.id.asc(),
            )
            .all()
        )

        if not entries:
            flash('No hay registros contables de ingresos para exportar.', 'error')
            return redirect(self.get_url(".index_view"))

        output_path = os.path.join(_admin_accounting_export_folder(), "ingresos_completo.xlsx")

        try:
            result = export_sales_accounting_entries(entries, output_path=output_path, overwrite=True)
            return send_file(
                result.output_path,
                as_attachment=True,
                download_name=result.filename,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        except AccountingExcelExportError:
            current_app.logger.exception("Flask Admin accounting sales export failed")
            flash('No se ha podido generar la exportación de ingresos.', 'error')
        except Exception:
            current_app.logger.exception("Unexpected Flask Admin accounting sales export error")
            flash('No se ha podido generar la exportación de ingresos.', 'error')

        return redirect(self.get_url(".index_view"))

    @expose('/export-aeat-accounting')
    def export_aeat_accounting(self):
        entries = (
            self.session.query(AccountingEntry)
            .filter_by(entry_type=AccountingEntry.ENTRY_TYPE_SALE)
            .order_by(
                AccountingEntry.invoice_date.asc(),
                AccountingEntry.invoice_number.asc(),
                AccountingEntry.id.asc(),
            )
            .all()
        )

        if not entries:
            flash('No hay registros contables de ingresos para exportar al libro AEAT.', 'error')
            return redirect(self.get_url(".index_view"))

        output_path = os.path.join(_admin_accounting_export_folder(), "aeat_expedidas_ingresos.xlsx")

        try:
            result = export_aeat_sales_ledger(entries, output_path=output_path, overwrite=True)
            return send_file(
                result.output_path,
                as_attachment=True,
                download_name=result.filename,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        except AeatSalesLedgerError as exc:
            current_app.logger.exception("Flask Admin AEAT sales ledger export failed")
            flash(f'No se puede generar el libro AEAT: {exc}', 'error')
        except Exception:
            current_app.logger.exception("Unexpected Flask Admin AEAT sales ledger export error")
            flash('No se ha podido generar el libro AEAT de ingresos.', 'error')

        return redirect(self.get_url(".index_view"))


class VeriFactuRecordAdminView(SafeModelView):
    can_create = False
    can_edit = False
    can_delete = False
    can_view_details = True

    column_list = [
        'id',
        'invoice_id',
        'record_type',
        'status',
        'invoice_number',
        'invoice_snapshot_hash',
        'record_payload_hash',
        'fingerprint_status',
        'fingerprint',
        'chain_sequence',
        'previous_record_id',
        'system_id',
        'software_name',
        'software_version',
        'ready_at',
        'created_at',
    ]
    column_details_list = [
        'id',
        'invoice_id',
        'provider',
        'mode',
        'record_type',
        'status',
        'schema_version',
        'invoice_number',
        'invoice_issued_at',
        'invoice_snapshot_hash',
        'record_payload_hash',
        'official_payload_schema_version',
        'chain_key',
        'chain_sequence',
        'fingerprint',
        'fingerprint_algorithm',
        'fingerprint_status',
        'fingerprint_input',
        'fingerprint_calculated_at',
        'previous_record_id',
        'previous_fingerprint',
        'is_first_record',
        'system_id',
        'software_name',
        'software_version',
        'installation_id',
        'producer_name',
        'producer_tax_id',
        'generation_timestamp',
        'generation_timezone',
        'ready_at',
        'issuer_tax_id',
        'recipient_tax_id',
        'total_amount',
        'currency',
        'created_at',
        'updated_at',
    ]
    column_searchable_list = [
        'invoice_number',
        'issuer_tax_id',
        'recipient_tax_id',
        'system_id',
    ]
    column_filters = [
        'record_type',
        'status',
        'fingerprint_status',
        'chain_key',
        'software_name',
        'ready_at',
        'created_at',
    ]
    column_sortable_list = [
        'id',
        'invoice_id',
        'record_type',
        'status',
        'invoice_number',
        'chain_sequence',
        'ready_at',
        'created_at',
    ]
    column_labels = {
        'id': 'ID',
        'invoice_id': 'Factura',
        'provider': 'Proveedor',
        'mode': 'Modalidad',
        'record_type': 'Tipo registro',
        'status': 'Estado',
        'schema_version': 'Versión esquema',
        'invoice_number': 'N.º factura',
        'invoice_issued_at': 'Emitida',
        'invoice_snapshot_hash': 'Hash snapshot interno',
        'record_payload_hash': 'Hash registro interno',
        'fingerprint': 'Huella VeriFactu',
        'fingerprint_algorithm': 'Algoritmo huella',
        'fingerprint_status': 'Estado huella',
        'chain_key': 'Clave de cadena',
        'chain_sequence': 'Secuencia',
        'official_payload_schema_version': 'Version payload oficial',
        'fingerprint_input': 'Cadena de huella',
        'fingerprint_calculated_at': 'Huella calculada',
        'previous_record_id': 'Registro anterior',
        'previous_fingerprint': 'Huella anterior',
        'is_first_record': 'Primer registro',
        'installation_id': 'N. instalacion',
        'producer_name': 'Productor',
        'producer_tax_id': 'NIF productor',
        'generation_timestamp': 'Generado',
        'generation_timezone': 'Huso horario',
        'ready_at': 'Preparado',
        'system_id': 'Instalación',
        'software_name': 'Software',
        'software_version': 'Versión software',
        'issuer_tax_id': 'NIF emisor',
        'recipient_tax_id': 'NIF destinatario',
        'total_amount': 'Total',
        'currency': 'Moneda',
        'created_at': 'Creado',
        'updated_at': 'Actualizado',
    }
    column_formatters = {
        'invoice_issued_at': _format_admin_invoice_datetime,
        'fingerprint_calculated_at': _format_admin_invoice_datetime,
        'generation_timestamp': _format_admin_invoice_datetime,
        'ready_at': _format_admin_invoice_datetime,
        'created_at': _format_admin_invoice_datetime,
        'updated_at': _format_admin_invoice_datetime,
        'total_amount': _format_admin_invoice_amount,
        'fingerprint': _format_admin_invoice_value,
        'fingerprint_algorithm': _format_admin_invoice_value,
        'previous_fingerprint': _format_admin_invoice_value,
    }
    column_formatters_detail = column_formatters
    column_default_sort = ('created_at', True)

    @action(
        'prepare_verifactu_records',
        'Preparar VeriFactu',
        'Calcular huella y marcar READY para los registros seleccionados?',
    )
    def action_prepare_verifactu_records(self, ids):
        current_app.logger.info(
            "VeriFactu admin prepare action entered ids=%r ids_type=%s",
            ids,
            type(ids).__name__,
        )
        selected_ids = list(ids or [])
        current_app.logger.info(
            "VeriFactu admin prepare action normalized ids=%r",
            selected_ids,
        )
        if not selected_ids:
            flash('Selecciona al menos un registro VeriFactu.', 'warning')
            return redirect(self.get_url(".index_view"))

        prepared = 0
        already_ready = 0
        skipped = 0
        missing = 0

        try:
            system_identity = verifactu_system_identity_from_config(current_app.config)
            for record_id in selected_ids:
                current_app.logger.info(
                    "VeriFactu admin prepare action loading record_id=%r",
                    record_id,
                )
                try:
                    record_pk = int(record_id)
                except (TypeError, ValueError):
                    missing += 1
                    continue

                record = self.session.get(VeriFactuRecord, record_pk)
                current_app.logger.info(
                    "VeriFactu admin prepare action loaded record id=%s status=%s",
                    getattr(record, "id", None),
                    getattr(record, "status", None),
                )
                if record is None:
                    missing += 1
                    continue
                if record.status == VeriFactuRecord.STATUS_READY:
                    already_ready += 1
                    continue
                if record.status != VeriFactuRecord.STATUS_BUILT:
                    skipped += 1
                    continue
                current_app.logger.info(
                    "VeriFactu admin prepare action calling prepare service record_id=%s",
                    record.id,
                )
                result = prepare_verifactu_record_for_submission(
                    record,
                    db_session=self.session,
                    system_identity=system_identity,
                )
                current_app.logger.info(
                    "VeriFactu admin prepare action prepare service returned record_id=%s prepared=%s",
                    record.id,
                    getattr(result, "prepared", None),
                )
                if result.prepared:
                    prepared += 1
                else:
                    already_ready += 1
            current_app.logger.info(
                "VeriFactu admin prepare action committing prepared=%s already_ready=%s skipped=%s missing=%s",
                prepared,
                already_ready,
                skipped,
                missing,
            )
            self.session.commit()
            current_app.logger.info(
                "VeriFactu admin prepare action committed prepared=%s already_ready=%s skipped=%s missing=%s",
                prepared,
                already_ready,
                skipped,
                missing,
            )

            messages = [f'Registros VeriFactu preparados: {prepared}.']
            if already_ready:
                messages.append(f'Ya preparados: {already_ready}.')
            if skipped:
                messages.append(f'Omitidos por estado no preparable: {skipped}.')
            if missing:
                messages.append(f'No encontrados: {missing}.')
            flash(' '.join(messages), 'success' if prepared else 'warning')
        except (
            VeriFactuRecordValidationError,
            VeriFactuRecordIntegrityError,
            VeriFactuRecordConcurrencyError,
        ) as exc:
            self.session.rollback()
            current_app.logger.warning("VeriFactu admin preparation rejected: %s", exc, exc_info=True)
            flash(str(exc), 'error')
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Unexpected VeriFactu admin preparation error")
            flash('No se han podido preparar los registros VeriFactu.', 'error')

        return redirect(self.get_url(".index_view"))

class CustomerPhotoRequestAdminView(SecureModelView):
    can_create = False
    can_edit = False
    can_delete = False
    can_view_details = True
    column_list = ("id", "order_id", "mode", "commercial_consent", "is_simulation", "status", "photo_count", "delivery_status", "created_at", "submitted_at")
    column_filters = ("order_id", "mode", "status")
    column_details_list = (*column_list, "actual_delivery_on", "participation_deadline_on", "receipt_accredited_on", "mailbox_confirmed_at", "reviewed_at", "reviewed_by", "review_note", "consent_version", "consent_at", "consent_revoked_at")

    def is_accessible(self):
        return bool(
            ADMIN_USER and ADMIN_PW
            and current_app.secret_key
            and current_app.secret_key != "sample key"
            and super().is_accessible()
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.column_formatters = {
            "id": self._format_request_id,
            "mode": self._format_request_mode,
            "commercial_consent": self._format_commercial_license,
            "submitted_at": self._format_review_deadline,
        }

    def _format_request_mode(self, view, context, model, name):
        return "20 € (invitación)" if model.mode == "incentive" else "Voluntaria sin incentivo"

    def _format_commercial_license(self, view, context, model, name):
        if has_active_commercial_license(model):
            return "Licencia histórica vigente: revisar alcance" if model.consent_version != PHOTO_LICENSE_VERSION else "Licencia aceptada"
        if model.consent_revoked_at:
            return "Licencia retirada"
        if model.commercial_consent:
            return "Licencia histórica o caducada: revisar"
        return "Sin autorización comercial"

    def _format_request_id(self, view, context, model, name):
        href = escape(self.get_url(".review", request_id=model.id))
        return Markup(f'<a href="{href}">#{model.id} · Revisar</a>')

    def _format_review_deadline(self, view, context, model, name):
        deadline = review_deadline_on(model)
        if not deadline:
            return "Pendiente de recepción" if model.status == "offered" else "No consta"
        overdue = model.status == "received" and madrid_today() > deadline
        label = f"Límite: {deadline.strftime('%d/%m/%Y')}"
        return Markup(f'<strong class="text-danger">{escape(label)} · VENCIDO</strong>') if overdue else label

    @expose("/opposition", methods=["GET", "POST"])
    def opposition(self):
        if request.method == "POST":
            if not _valid_work_order_csrf_token(request.form.get("csrf_token")):
                return Response("Solicitud no autorizada", 403)
            try:
                register_photo_promotion_opt_out(
                    request.form.get("email"), source="admin", session=self.session,
                )
                self.session.commit()
                flash("Oposición a futuras invitaciones fotográficas registrada.", "success")
            except CustomerPhotoError as exc:
                self.session.rollback()
                flash(str(exc), "error")
            except Exception:
                self.session.rollback()
                current_app.logger.exception("Could not register photo promotion opposition")
                flash("No se pudo registrar la oposición.", "error")
            return redirect(self.get_url(".opposition"))
        return self.render("admin/customer_photo_opposition.html", csrf_token=_issue_work_order_csrf_token())

    @expose("/review/<int:request_id>", methods=["GET", "POST"])
    def review(self, request_id):
        item = self.session.get(CustomerPhotoRequest, request_id)
        if item is None:
            return Response("Solicitud no encontrada", 404)
        if request.method == "POST":
            if not _valid_work_order_csrf_token(request.form.get("csrf_token")):
                return Response("Solicitud no autorizada", 403)
            decision = request.form.get("decision")
            try:
                if decision in {"approve", "reject"}:
                    review_photo_request(
                        request_id=request_id, decision=decision,
                        note=request.form.get("note"),
                        actor=(request.authorization or {}).get("username") or "admin",
                        session=self.session,
                        app=current_app,
                    )
                elif decision == "note_correction":
                    item = self.session.query(CustomerPhotoRequest).filter_by(id=request_id).with_for_update().one()
                    if item.status != "received":
                        raise CustomerPhotoError("Solo se documentan correcciones de fotografías recibidas pendientes de revisión.")
                    kind = request.form.get("correction_kind")
                    note = str(request.form.get("note") or "").strip()
                    if kind not in {"correction_requested", "correction_received"} or not note or len(note) > 2000:
                        raise CustomerPhotoError("Indica el tipo y una observación de hasta 2000 caracteres.")
                    received_on = None
                    if kind == "correction_received":
                        try:
                            received_on = date.fromisoformat(str(request.form.get("correction_received_on") or ""))
                        except ValueError as exc:
                            raise CustomerPhotoError("Indica la fecha acreditada de recepción de las fotos corregidas.") from exc
                        if (received_on > madrid_today() or not item.receipt_accredited_on
                                or received_on < item.receipt_accredited_on):
                            raise CustomerPhotoError("La recepción corregida debe ser posterior a la inicial y no futura.")
                    self.session.add(CustomerPhotoFollowupNote(
                        request_id=request_id, kind=kind, note=note,
                        received_on=received_on,
                        created_by=(request.authorization or {}).get("username") or "admin",
                    ))
                elif decision == "confirm_mail":
                    if request.form.get("mail_verified") != "yes":
                        raise CustomerPhotoError("Confirma que has comprobado el correo y sus adjuntos.")
                    item = self.session.query(CustomerPhotoRequest).filter_by(id=request_id).with_for_update().one()
                    stalled = item.delivery_status == "sending" and item.delivery_started_at and item.delivery_started_at <= utcnow() - timedelta(minutes=10)
                    if (item.delivery_status not in {"accepted", "unknown"} and not stalled) or item.status not in {"offered", "received"}:
                        raise CustomerPhotoError("No hay un envío de fotografías pendiente de conciliación.")
                    if not item.receipt_accredited_on:
                        received_raw = str(request.form.get("mail_received_on") or "").strip()
                        if received_raw:
                            try:
                                received_on = date.fromisoformat(received_raw)
                            except ValueError as exc:
                                raise CustomerPhotoError("La fecha de recepción del correo no es válida.") from exc
                            if received_on > madrid_today() or (item.actual_delivery_on and received_on < item.actual_delivery_on):
                                raise CustomerPhotoError("La fecha de recepción no puede ser futura ni anterior a la entrega.")
                            item.receipt_accredited_on = received_on
                        elif item.delivery_status in {"unknown", "sending"}:
                            raise CustomerPhotoError("Indica la fecha acreditada de recepción del correo.")
                    item.delivery_status = "accepted"
                    item.status = "received"
                    item.submitted_at = item.submitted_at or utcnow()
                    item.mailbox_confirmed_at = utcnow()
                    item.mailbox_confirmed_by = (request.authorization or {}).get("username") or "admin"
                    item.review_note = "Recepción de adjuntos comprobada en el buzón."
                elif decision == "revoke":
                    item = self.session.query(CustomerPhotoRequest).filter_by(id=request_id).with_for_update().one()
                    item.token_revoked_at = utcnow()
                    if item.commercial_consent:
                        item.consent_revoked_at = utcnow()
                    item.status = "revoked"
                else:
                    raise CustomerPhotoError("Acción no válida.")
                self.session.commit()
                flash("Solicitud actualizada.", "success")
            except CustomerPhotoError as exc:
                self.session.rollback()
                flash(str(exc), "error")
            except Exception:
                self.session.rollback()
                current_app.logger.exception("Could not update customer photo request_id=%s", request_id)
                flash("No se ha podido actualizar la solicitud.", "error")
            return redirect(self.get_url(".review", request_id=request_id))
        return self.render(
            "admin/customer_photo_review.html", item=item,
            commercial_license_active=has_active_commercial_license(item),
            commercial_license_historical=bool(has_active_commercial_license(item) and item.consent_version != PHOTO_LICENSE_VERSION),
            commercial_license_expires_at=commercial_license_expires_at(item),
            review_deadline=review_deadline_on(item),
            review_overdue=bool(item.status == "received" and review_deadline_on(item) and madrid_today() > review_deadline_on(item)),
            csrf_token=_issue_work_order_csrf_token(),
            review_url=self.get_url(".review", request_id=request_id),
            resend_url=self.get_url(".resend", request_id=request_id),
            opposition_url=self.get_url(".opposition"),
        )

    @expose("/resend/<int:request_id>", methods=["POST"])
    def resend(self, request_id):
        if not _valid_work_order_csrf_token(request.form.get("csrf_token")):
            return Response("Solicitud no autorizada", 403)
        if not current_app.config.get("CUSTOMER_PHOTOS_ENABLED"):
            flash("La solicitud de fotografías está desactivada.", "error")
            return redirect(self.get_url(".review", request_id=request_id))
        try:
            item = self.session.query(CustomerPhotoRequest).filter_by(id=request_id).with_for_update().one_or_none()
            if not item or item.order.order_status != "entregado":
                raise CustomerPhotoError("Solo se puede reenviar una solicitud de un pedido entregado.")
            link = rotate_photo_link(item, app=current_app)
            self.session.commit()
        except CustomerPhotoError as exc:
            self.session.rollback()
            flash(str(exc), "error")
            return redirect(self.get_url(".review", request_id=request_id))
        options = dict(item.email_options or {})
        options.update(
            status="entregado", send_email=True, photo_request_mode=item.mode,
            photo_request_url=link, photo_terms_url=item.terms_url,
            photo_is_simulation=item.is_simulation,
        )
        change = OrderUpdateEmailChange(
            old_order_status="enviado", new_order_status="entregado",
            old_estimated_delivery_at=item.order.estimated_delivery_at,
            new_estimated_delivery_at=item.order.estimated_delivery_at,
            old_estimated_delivery_note=item.order.estimated_delivery_note,
            new_estimated_delivery_note=item.order.estimated_delivery_note,
            status_email_options=options,
        )
        sent = send_order_update_email(order=item.order, change=change, logger=current_app.logger)
        if sent:
            item.email_sent_at = utcnow()
        else:
            item.email_failed_at = utcnow()
        try:
            self.session.commit()
        except Exception:
            self.session.rollback()
            current_app.logger.exception("Could not record photo email status request_id=%s", request_id)
        flash("Email reenviado." if sent else "El email no se pudo enviar; la solicitud sigue pendiente.", "success" if sent else "warning")
        return redirect(self.get_url(".review", request_id=request_id))


# ========================== SETUP ADMIN ==========================
def setup_admin(app):
    # La clave de sesion se configura y valida antes de registrar el admin.
    app.config['FLASK_ADMIN_SWATCH'] = 'sandstone'

    @app.context_processor
    def admin_csrf_template_context():
        return {"admin_csrf_token": issue_admin_csrf_token}

    # Monta Flask-Admin en /admin
    admin = Admin(
        app,
        name='MetalWolft Administración',
        index_view=SecureAdminIndexView(name='Resumen'),
        template_mode='bootstrap3',
        url='/admin'
    )

    # Native Flask-Admin categories keep all view endpoints and URLs unchanged.
    admin.add_view(SafeModelView(Categories, db.session, name="Categorías", category="Catálogo"))
    admin.add_view(SafeModelView(Subcategories, db.session, name="Subcategorías", category="Catálogo"))
    admin.add_view(ProductAdminView(Products, db.session, name="Productos", category="Catálogo"))
    admin.add_view(ProductPriceAdminView(name="Gestión de precios", endpoint="productprices", category="Catálogo"))
    admin.add_view(SafeModelView(ProductImages, db.session, name="Imágenes de producto", category="Catálogo"))
    admin.add_view(PaintReferenceAdminView(PaintReference, db.session, name="Referencias y precios", category="Inventario"))
    admin.add_view(PaintConsumptionConfigAdminView(PaintConsumptionConfig, db.session, name="Consumos medios", category="Inventario"))
    admin.add_view(PaintColorLinkAdminView(PaintColorLink, db.session, name="Colores comerciales", category="Inventario"))
    admin.add_view(PaintInventoryAdminView(name="Stock de pinturas", endpoint="paintinventory", category="Inventario"))
    admin.add_view(PaintWorkSessionAdminView(name="Sesiones de pintura", endpoint="paintwork", category="Inventario"))
    admin.add_view(PaintAutoIssueAdminView(name="Consumos pendientes", endpoint="paintissues", category="Inventario"))

    admin.add_view(OrderAdminView(Orders, db.session, name="Pedidos", category="Ventas"))
    admin.add_view(CommercialAnalyticsView(name="Analítica comercial", endpoint="commercialanalytics"))
    admin.add_view(CustomerPhotoRequestAdminView(
        CustomerPhotoRequest, db.session, name="Fotografías de clientes", category="Ventas",
    ))
    admin.add_view(ManualOrderDraftAdminView(ManualOrderDraft, db.session, name="Pedidos manuales", category="Ventas"))
    admin.add_view(OrderDetailsAdminView(OrderDetails, db.session, name="Líneas de pedido", category="Ventas"))
    admin.add_view(CartAdminView(Cart, db.session, name="Carritos", category="Ventas"))

    admin.add_view(DesignRequestAdminView(DesignRequest, db.session, name="Solicitudes", category="Diseño previo"))
    admin.add_view(DesignServiceConfigAdminView(DesignServiceConfig, db.session, name="Configuración", category="Diseño previo"))
    admin.add_view(DesignServicePriceTierAdminView(DesignServicePriceTier, db.session, name="Tarifas", category="Diseño previo"))

    admin.add_view(UsersAdminView(Users, db.session, name="Usuarios", category="Clientes"))
    admin.add_view(FavoritesAdminView(Favorites, db.session, name="Favoritos", category="Clientes"))
    admin.add_view(SafeModelView(Comments, db.session, name="Comentarios", category="Clientes"))

    admin.add_view(InvoiceAdminView(Invoices, db.session, name="Facturas", category="Facturación"))
    admin.add_view(ManualInvoiceDraftAdminView(ManualInvoiceDraft, db.session, name="Facturas manuales", category="Facturación"))
    admin.add_view(SupplierInvoiceAdminView(SupplierInvoice, db.session, name="Facturas recibidas", category="Facturación"))
    admin.add_view(VeriFactuRecordAdminView(VeriFactuRecord, db.session, name="VeriFactu", category="Facturación"))

    admin.add_view(SafeModelView(Posts, db.session, name="Publicaciones", category="Contenido"))

    admin.add_view(DeliveryEstimateConfigAdminView(DeliveryEstimateConfig, db.session, name="Entrega estimada", category="Configuración"))
    admin.add_view(DeliveryHolidayCalendarAdminView(DeliveryHolidayCalendar, db.session, name="Calendarios BOE", category="Configuración"))
    admin.add_view(DeliveryNationalHolidayAdminView(DeliveryNationalHoliday, db.session, name="Festivos nacionales", category="Configuración"))
    admin.add_view(GoogleAdsMonthlySpendAdminView(GoogleAdsMonthlySpend, db.session, name="Google Ads", category="Configuración"))
