from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Enum, event, text
import random
import string
import uuid
from datetime import datetime
from decimal import Decimal
from flask import current_app
from slugify import slugify

db = SQLAlchemy()


def _serialize_screw_configuration(anclaje, screw_option, screw_length_mm, screw_supplement):
    from api.utils import DEFAULT_CONFIGURATOR_SCREW_OPTION, resolve_screw_configuration

    normalized_option = screw_option or DEFAULT_CONFIGURATOR_SCREW_OPTION
    normalized_length = screw_length_mm
    normalized_supplement = screw_supplement
    if normalized_length is None:
        legacy_configuration = resolve_screw_configuration(anclaje, normalized_option)
        if legacy_configuration:
            normalized_option = legacy_configuration["screw_option"]
            normalized_length = legacy_configuration["screw_length_mm"]
            if normalized_supplement is None:
                normalized_supplement = legacy_configuration["screw_supplement"]

    return {
        "screw_option": normalized_option,
        "screw_length_mm": normalized_length,
        "screw_supplement": float(normalized_supplement or 0.0),
    }

class DeliveryEstimateConfig(db.Model):
    __tablename__ = 'delivery_estimate_config'
    __table_args__ = (
        db.CheckConstraint('quantity_four_to_five_days >= 0 AND quantity_six_or_more_days >= 0 AND hinged_product_days >= 0', name='ck_delivery_estimate_supplements_nonnegative'),
    )
    id = db.Column(db.Integer, primary_key=True)
    delivery_days = db.Column(db.Integer, nullable=False, default=15) 
    range_days = db.Column(db.Integer, nullable=False, default=7)   
    is_active = db.Column(db.Boolean, default=True)
    quantity_four_to_five_days = db.Column(db.Integer, nullable=False, default=2)
    quantity_six_or_more_days = db.Column(db.Integer, nullable=False, default=5)
    hinged_product_days = db.Column(db.Integer, nullable=False, default=3)

    def to_dict(self):
        from api.delivery_estimate_service import estimate_with_calendar

        return estimate_with_calendar(db.session, self)[0]


class DeliveryHolidayCalendar(db.Model):
    __tablename__ = 'delivery_holiday_calendar'
    year = db.Column(db.Integer, primary_key=True)
    boe_url = db.Column(db.String(255), nullable=False)
    is_complete = db.Column(db.Boolean, nullable=False, default=False)
    holidays = db.relationship('DeliveryNationalHoliday', back_populates='calendar', cascade='all, delete-orphan')


class DeliveryNationalHoliday(db.Model):
    __tablename__ = 'delivery_national_holiday'
    id = db.Column(db.Integer, primary_key=True)
    year = db.Column(db.Integer, db.ForeignKey('delivery_holiday_calendar.year', ondelete='CASCADE'), nullable=False)
    day = db.Column(db.Date, nullable=False, unique=True)
    name = db.Column(db.String(120), nullable=False)
    calendar = db.relationship('DeliveryHolidayCalendar', back_populates='holidays')


class GoogleAdsMonthlySpend(db.Model):
    """Manually confirmed Google Ads service cost for one calendar month, in EUR."""

    __tablename__ = "google_ads_monthly_spend"
    __table_args__ = (
        db.UniqueConstraint("year", "month", name="uq_google_ads_spend_year_month"),
        db.CheckConstraint("year BETWEEN 1 AND 9999", name="ck_google_ads_spend_year_valid"),
        db.CheckConstraint("month BETWEEN 1 AND 12", name="ck_google_ads_spend_month_valid"),
        db.CheckConstraint("amount >= 0", name="ck_google_ads_spend_amount_nonnegative"),
    )

    id = db.Column(db.Integer, primary_key=True)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    note = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )


class GoogleAdsMonthlySpendChange(db.Model):
    """Immutable audit trail for manual monthly cost changes."""

    __tablename__ = "google_ads_monthly_spend_change"

    id = db.Column(db.Integer, primary_key=True)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    old_amount = db.Column(db.Numeric(12, 2), nullable=True)
    new_amount = db.Column(db.Numeric(12, 2), nullable=False)
    changed_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())


class GoogleAdsImportedMonthlyCost(db.Model):
    """Source-backed monthly Google Ads cost, separate from manual estimates."""

    __tablename__ = "google_ads_imported_monthly_cost"
    __table_args__ = (
        db.UniqueConstraint("year", "month", name="uq_ads_import_year_month"),
        db.CheckConstraint("year BETWEEN 1900 AND 9998", name="ck_ads_import_year"),
        db.CheckConstraint("month BETWEEN 1 AND 12", name="ck_ads_import_month"),
        db.CheckConstraint("source_days BETWEEN 1 AND 31", name="ck_ads_import_days"),
        db.CheckConstraint("cost_eur >= 0 AND cost_product_eur >= 0 AND cost_without_product_eur >= 0",
                           name="ck_ads_import_cost_nonnegative"),
        db.CheckConstraint("ROUND(cost_eur - cost_product_eur - cost_without_product_eur, 2) = 0",
                           name="ck_ads_import_cost_components"),
    )

    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.String(255), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    source_start = db.Column(db.Date, nullable=False)
    source_end = db.Column(db.Date, nullable=False)
    source_days = db.Column(db.Integer, nullable=False)
    cost_eur = db.Column(db.Numeric(12, 2), nullable=False)
    cost_product_eur = db.Column(db.Numeric(12, 2), nullable=False)
    cost_without_product_eur = db.Column(db.Numeric(12, 2), nullable=False)
    status = db.Column(db.String(100), nullable=False)
    import_filename = db.Column(db.String(255), nullable=False)
    imported_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())


class GoogleAdsPurchaseMonthly(db.Model):
    """Purchase attribution from one Ads campaign, never an ecommerce order."""

    __tablename__ = "google_ads_purchase_monthly"
    __table_args__ = (
        db.UniqueConstraint("year", "month", name="uq_ads_purchase_year_month"),
        db.CheckConstraint("month BETWEEN 1 AND 12", name="ck_ads_purchase_month"),
        db.CheckConstraint("conversions >= 0 AND value_eur >= 0", name="ck_ads_purchase_values"),
        db.CheckConstraint("manual_conversions >= 0 AND manual_value_eur >= 0", name="ck_ads_purchase_manual_values"),
    )

    id = db.Column(db.Integer, primary_key=True)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    conversions = db.Column(db.Numeric(12, 2), nullable=True)
    value_eur = db.Column(db.Numeric(12, 2), nullable=True)
    source_start = db.Column(db.Date, nullable=True)
    source_end = db.Column(db.Date, nullable=True)
    import_filename = db.Column(db.String(255), nullable=True)
    imported_at = db.Column(db.DateTime, nullable=True)
    manual_conversions = db.Column(db.Numeric(12, 2), nullable=True)
    manual_value_eur = db.Column(db.Numeric(12, 2), nullable=True)
    manual_updated_at = db.Column(db.DateTime, nullable=True)


class DesignServiceConfig(db.Model):
    """Single persisted configuration for the paid design-preview service."""

    __tablename__ = "design_service_config"
    __table_args__ = (
        db.CheckConstraint("id = 1", name="ck_design_service_config_singleton"),
        db.CheckConstraint("base_price_gross > 0", name="ck_design_service_config_price_positive"),
        db.CheckConstraint("currency = 'EUR'", name="ck_design_service_config_currency_eur"),
        db.CheckConstraint("lead_time_hours > 0", name="ck_design_service_config_lead_time_positive"),
    )

    id = db.Column(db.Integer, primary_key=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    base_price_gross = db.Column(db.Numeric(12, 2), nullable=False, server_default="24.95")
    currency = db.Column(db.String(3), nullable=False, default="EUR", server_default="EUR")
    lead_time_hours = db.Column(db.Integer, nullable=False, default=24, server_default="24")
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )
    price_tiers = db.relationship(
        "DesignServicePriceTier",
        backref="config",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="DesignServicePriceTier.min_design_count.asc()",
    )


class DesignServicePriceTier(db.Model):
    """Optional quantity tier. The largest matching minimum wins."""

    __tablename__ = "design_service_price_tiers"
    __table_args__ = (
        db.CheckConstraint("min_design_count > 1", name="ck_design_price_tier_min_count"),
        db.CheckConstraint("unit_price_gross > 0", name="ck_design_price_tier_unit_positive"),
    )

    id = db.Column(db.Integer, primary_key=True)
    config_id = db.Column(
        db.Integer,
        db.ForeignKey("design_service_config.id"),
        nullable=False,
        default=1,
        server_default="1",
    )
    min_design_count = db.Column(db.Integer, nullable=False, unique=True)
    unit_price_gross = db.Column(db.Numeric(12, 2), nullable=False)


class DesignRequest(db.Model):
    """Operational request for a paid, non-shippable design preview."""

    __tablename__ = "design_requests"
    __table_args__ = (
        db.CheckConstraint(
            "status IN ('pending_payment', 'pending', 'in_progress', 'delivered', 'cancelled')",
            name="ck_design_requests_status_valid",
        ),
        db.CheckConstraint("price_gross > 0", name="ck_design_requests_price_positive"),
        db.CheckConstraint("subtotal_gross > 0", name="ck_design_requests_subtotal_positive"),
        db.CheckConstraint("discount_amount >= 0", name="ck_design_requests_discount_nonnegative"),
        db.CheckConstraint("currency = 'EUR'", name="ck_design_requests_currency_eur"),
        db.UniqueConstraint("user_id", "creation_key", name="uq_design_requests_user_creation_key"),
    )

    STATUS_PENDING_PAYMENT = "pending_payment"
    STATUS_PENDING = "pending"
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_DELIVERED = "delivered"
    STATUS_CANCELLED = "cancelled"

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(32), nullable=False, unique=True)
    creation_key = db.Column(db.String(64), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=True, unique=True)
    subtotal_gross = db.Column(db.Numeric(12, 2), nullable=False)
    price_gross = db.Column(db.Numeric(12, 2), nullable=False)
    discount_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0, server_default="0")
    pricing_tier_min_design_count = db.Column(db.Integer, nullable=True)
    currency = db.Column(db.String(3), nullable=False, default="EUR", server_default="EUR")
    lead_time_hours = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(24), nullable=False, default=STATUS_PENDING_PAYMENT, server_default=STATUS_PENDING_PAYMENT)
    requested_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    paid_at = db.Column(db.DateTime, nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    delivered_at = db.Column(db.DateTime, nullable=True)
    cancelled_at = db.Column(db.DateTime, nullable=True)
    result_storage_key = db.Column(db.String(500), nullable=True)
    result_filename = db.Column(db.String(255), nullable=True)
    result_mime = db.Column(db.String(100), nullable=True)
    result_size = db.Column(db.Integer, nullable=True)
    result_sha256 = db.Column(db.String(64), nullable=True)
    customer_message = db.Column(db.Text, nullable=True)

    user = db.relationship("Users", backref="design_requests", lazy=True)
    order = db.relationship("Orders", backref=db.backref("design_request", uselist=False), lazy=True)
    items = db.relationship(
        "DesignRequestItem",
        backref="design_request",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="DesignRequestItem.id.asc()",
    )

    def __repr__(self):
        return f"<DesignRequest {self.reference} {self.status}>"


class DesignRequestItem(db.Model):
    """One unique model and dimension pair included in a design request."""

    __tablename__ = "design_request_items"
    __table_args__ = (
        db.CheckConstraint("width_cm > 0", name="ck_design_request_items_width_positive"),
        db.CheckConstraint("height_cm > 0", name="ck_design_request_items_height_positive"),
        db.UniqueConstraint(
            "design_request_id",
            "product_id",
            "width_cm",
            "height_cm",
            name="uq_design_request_items_model_dimensions",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    design_request_id = db.Column(db.Integer, db.ForeignKey("design_requests.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    product_name = db.Column(db.String(255), nullable=False)
    width_cm = db.Column(db.Numeric(8, 2), nullable=False)
    height_cm = db.Column(db.Numeric(8, 2), nullable=False)
    order_detail_id = db.Column(db.Integer, db.ForeignKey("order_details.id"), nullable=True, unique=True)

    product = db.relationship("Products", backref="design_request_items", lazy=True)
    order_detail = db.relationship("OrderDetails", foreign_keys=[order_detail_id], lazy=True)
    deliverables = db.relationship(
        "DesignDeliverable", backref="item", lazy=True,
        order_by="DesignDeliverable.id.asc()",
    )

    def __repr__(self):
        return f"<DesignRequestItem {self.design_request_id} {self.product_id}>"


class DesignDeliverable(db.Model):
    __tablename__ = "design_deliverables"
    __table_args__ = (
        db.CheckConstraint("kind IN ('glb', 'image', 'pdf')", name="ck_design_deliverables_kind"),
        db.CheckConstraint("size_bytes > 0", name="ck_design_deliverables_size"),
        db.Index("ix_design_deliverables_item_active", "design_request_item_id", "active"),
    )

    id = db.Column(db.Integer, primary_key=True)
    design_request_item_id = db.Column(
        db.Integer, db.ForeignKey("design_request_items.id"), nullable=False
    )
    kind = db.Column(db.String(8), nullable=False)
    storage_key = db.Column(db.String(500), nullable=False, unique=True)
    filename = db.Column(db.String(255), nullable=False)
    mime_type = db.Column(db.String(100), nullable=False)
    size_bytes = db.Column(db.Integer, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    retired_at = db.Column(db.DateTime, nullable=True)


class Users(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(120), nullable=True)
    credential_version = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    firstname = db.Column(db.String(100), nullable=True)
    lastname = db.Column(db.String(100), nullable=True)
    phone = db.Column(db.String(50), nullable=True)
    is_active = db.Column(db.Boolean, default=True)
    is_admin = db.Column(db.Boolean, default=False) 
    shipping_address = db.Column(db.String(200), nullable=True)
    shipping_city = db.Column(db.String(100), nullable=True)
    shipping_postal_code = db.Column(db.String(20), nullable=True)
    billing_address = db.Column(db.String(200), nullable=True)
    billing_city = db.Column(db.String(100), nullable=True)
    billing_postal_code = db.Column(db.String(20), nullable=True)
    CIF = db.Column(db.String(20), nullable=True)

    def __repr__(self):
        return f'<User {self.id}: {self.firstname} {self.lastname}>'

    def serialize(self):
        return {
            "id": self.id,
            "firstname": self.firstname,
            "lastname": self.lastname,
            "phone": self.phone,
            "is_active": self.is_active,
            "email": self.email,
            "is_admin": self.is_admin,  
            "shipping_address": self.shipping_address,
            "shipping_city": self.shipping_city,
            "shipping_postal_code": self.shipping_postal_code,
            "billing_address": self.billing_address,
            "billing_city": self.billing_city,
            "billing_postal_code": self.billing_postal_code,
            "CIF": self.CIF,
        }


class ExternalIdentity(db.Model):
    __tablename__ = "external_identities"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    provider = db.Column(db.String(32), nullable=False)
    provider_subject = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    __table_args__ = (
        db.UniqueConstraint("provider", "provider_subject", name="uq_external_identity_provider_subject"),
        db.UniqueConstraint("user_id", "provider", name="uq_external_identity_user_provider"),
    )


class Posts(db.Model):
    __tablename__ = 'posts'
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    image_url = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, onupdate=datetime.utcnow)
    slug = db.Column(db.String(100), unique=True, nullable=False)  

    # Relación con el modelo de Users
    author = db.relationship('Users', backref='posts', lazy=True)

    def __repr__(self):
        return f'<Post {self.id}: {self.title}>'

    def serialize(self):
        return {
            "id": self.id,
            "title": self.title,
            "content": self.content,
            "author_id": self.author_id,
            "image_url": self.image_url,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "slug": self.slug
        }

    def generate_slug(self):
        self.slug = slugify(self.title)


class Comments(db.Model):
    __tablename__ = 'comments'
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text, nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('posts.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    post = db.relationship('Posts', backref='comments', lazy=True)

    user = db.relationship('Users', backref='comments', lazy=True)

    def __repr__(self):
        return f'<Comment {self.id} on Post {self.post_id} by User {self.user_id}>'

    def serialize(self):
        return {
            "id": self.id,
            "content": self.content,
            "post_id": self.post_id,
            "user_id": self.user_id,
            "created_at": self.created_at,
        }


class Products(db.Model):
    __tablename__ = "products"
    __table_args__ = (
        db.CheckConstraint(
            "published OR NOT available_for_sale",
            name="ck_products_published_available_for_sale",
        ),
        db.CheckConstraint(
            "opening_type IN ('fixed', 'hinged')",
            name="ck_products_opening_type",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    sort_order = db.Column(db.Integer, default=0)   
    slug = db.Column(db.String(120), unique=True, nullable=False)
    nombre = db.Column(db.String(100), nullable=False)
    descripcion = db.Column(db.Text, nullable=False)
    descripcion_seo = db.Column(db.Text, nullable=True)
    titulo_seo = db.Column(db.String(180), nullable=True)
    h1_seo = db.Column(db.String(180), nullable=True)
    es_mas_vendido = db.Column(db.Boolean, default=False)
    es_nuevo_diseno = db.Column(db.Boolean, default=False)
    published = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=db.true(),
    )
    available_for_sale = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=db.true(),
    )
    precio = db.Column(db.Float, nullable=False)
    precio_rebajado = db.Column(db.Float, nullable=True)
    porcentaje_rebaja = db.Column(db.Integer, nullable=True)
    categoria_id = db.Column(db.Integer, db.ForeignKey('categories.id'), nullable=False)
    subcategoria_id = db.Column(db.Integer, db.ForeignKey('subcategories.id'), nullable=True)
    imagen = db.Column(db.String(200), nullable=True)
    opening_type = db.Column(
        db.String(16),
        nullable=False,
        default="fixed",
        server_default="fixed",
    )
    has_abatible = db.Column(db.Boolean, default=False)
    has_door_model = db.Column(db.Boolean, default=False)
    images = db.relationship(
        'ProductImages', backref='product', lazy=True,
        order_by=lambda: (db.func.coalesce(ProductImages.position, 2147483647), ProductImages.id),
    )
    categoria = db.relationship('Categories', backref='products', lazy=True)
    subcategoria = db.relationship('Subcategories', backref='products', lazy=True)

    def __repr__(self):
        return f'<Product {self.id}: {self.nombre}>'


    def generate_slug(self):
        from slugify import slugify
        self.slug = slugify(self.nombre)


    def serialize(self):
        rebajado = self.precio_rebajado if self.precio_rebajado else None
        from api.product_discount import calculate_discount_percentage

        try:
            porcentaje = calculate_discount_percentage(self.precio, rebajado)
        except ValueError:
            porcentaje = None
        return {
            "id": self.id,
            "slug": self.slug,
            "nombre": self.nombre,
            "descripcion": self.descripcion,
            "descripcion_seo": self.descripcion_seo,
            "titulo_seo": self.titulo_seo,
            "h1_seo": self.h1_seo,
            "precio": int(self.precio) if self.precio == int(self.precio) else self.precio,
            "precio_rebajado": int(rebajado) if rebajado and rebajado == int(rebajado) else rebajado,
            "porcentaje_rebaja": porcentaje,
            "categoria_id": self.categoria_id,
            "category_slug": self.categoria.slug, 
            "subcategoria_id": self.subcategoria_id,
            "imagen": self.imagen,
            "opening_type": self.opening_type,
            "has_abatible": self.has_abatible,
            "has_door_model": self.has_door_model,
            "es_mas_vendido": self.es_mas_vendido,
            "es_nuevo_diseno": self.es_nuevo_diseno,
            "available_for_sale": self.available_for_sale,
        }

    def serialize_with_images(self):
        return {
            **self.serialize(),
            "images": [image.serialize() for image in self.ordered_additional_images()],
            "categoria_nombre": self.categoria.nombre,
            "subcategoria_nombre": self.subcategoria.nombre if self.subcategoria else None,
        }

    def ordered_additional_images(self):
        seen = {(self.imagen or "").strip()}
        result = []
        for image in self.images:
            url = image.image_url.strip()
            if url and url not in seen:
                seen.add(url)
                result.append(image)
        return result


class ProductImages(db.Model):
    __tablename__ = "product_images"
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    image_url = db.Column(db.String(255), nullable=False)
    position = db.Column(db.Integer, nullable=True)

    def __repr__(self):
        return f'<ProductImage {self.id}: {self.image_url}>'

    def serialize(self):
        return {
            "id": self.id,
            "product_id": self.product_id,
            "image_url": self.image_url,
            "position": self.position,
        }


class Categories(db.Model):
    __tablename__ = "categories"
    id = db.Column(db.Integer, primary_key=True)
    sort_order = db.Column(db.Integer, default=0) 
    nombre = db.Column(db.String(100), nullable=False)
    descripcion = db.Column(db.Text, nullable=True)
    parent_id = db.Column(db.Integer, db.ForeignKey('categories.id'), nullable=True)
    image_url = db.Column(db.String(255), nullable=True)
    slug = db.Column(db.String(100), unique=True, nullable=False)  

    children = db.relationship('Categories', backref=db.backref('parent', remote_side=[id]), lazy=True)

    def __repr__(self):
        return f'<Category {self.id}: {self.nombre}>'

    def serialize(self):
        return {
            "id": self.id,
            "nombre": self.nombre,
            "descripcion": self.descripcion,
            "parent_id": self.parent_id,
            "image_url": self.image_url,
            "slug": self.slug
        }

    def generate_slug(self):
        self.slug = slugify(self.nombre)


class Subcategories(db.Model):
    __tablename__ = "subcategories"
    id = db.Column(db.Integer, primary_key=True)
    sort_order = db.Column(db.Integer, default=0)   
    nombre = db.Column(db.String(100), nullable=False)
    descripcion = db.Column(db.Text, nullable=True)
    categoria_id = db.Column(db.Integer, db.ForeignKey('categories.id'), nullable=False)
    categoria = db.relationship('Categories', backref='subcategories', lazy=True)  
    def __repr__(self):
        return f'<Subcategory {self.id}: {self.nombre}>'
    def serialize(self):
        return {
            "id": self.id,
            "nombre": self.nombre,
            "descripcion": self.descripcion,
            "categoria_id": self.categoria_id
        }


class Orders(db.Model):
    __tablename__ = "orders"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    order_date = db.Column(db.DateTime, default=db.func.current_timestamp())
    total_amount = db.Column(db.Float, nullable=False)
    shipping_cost = db.Column(db.Float, nullable=True, default=0.0)
    discount_code = db.Column(db.String(50), nullable=True)        
    discount_value = db.Column(db.Float, nullable=True, default=0.0) 
    order_status = db.Column(db.String(50), nullable=False, default="pendiente")
    invoice_number = db.Column(db.String(50), nullable=True, unique=True)
    locator = db.Column(db.String(10), nullable=False, unique=True)
    estimated_delivery_at = db.Column(db.Date, nullable=True)             
    estimated_delivery_note = db.Column(db.String(255), nullable=True)     
    original_delivery_start_at = db.Column(db.Date, nullable=True)
    original_delivery_end_at = db.Column(db.Date, nullable=True)
    automatic_delivery_at = db.Column(db.Date, nullable=True)
    delivery_date_changes = db.relationship(
        'OrderDeliveryDateChange', back_populates='order', lazy=True,
        order_by='OrderDeliveryDateChange.id',
    )

    user = db.relationship('Users', backref='orders', lazy=True)
    order_details = db.relationship('OrderDetails', backref='order', lazy=True)
    work_order = db.relationship(
        'WorkOrder',
        back_populates='order',
        uselist=False,
        cascade='all, delete-orphan',
    )
    confirmed_order_context = db.relationship(
        "ConfirmedOrderContext",
        back_populates="order",
        uselist=False,
        cascade="all, delete-orphan",
    )
    customer_photo_request = db.relationship(
        "CustomerPhotoRequest", back_populates="order", uselist=False,
    )

    @property
    def shipping_address_summary(self):
        from api.order_shipping import (
            shipping_address_from_order,
            shipping_address_lines,
        )

        shipping_address = shipping_address_from_order(self)
        return "\n".join(shipping_address_lines(shipping_address)) or None

    @property
    def customer_phone_snapshot(self):
        """Return the canonical frozen telephone, retaining the legacy checkout fallback."""
        from api.order_confirmation_context import get_order_customer_snapshot

        customer_snapshot = get_order_customer_snapshot(self)
        if not isinstance(customer_snapshot, dict):
            return None

        phone = customer_snapshot.get("phone")
        return phone.strip() if isinstance(phone, str) and phone.strip() else None

    @property
    def order_type_label(self):
        line_types = {
            (detail.line_type or "physical") for detail in (self.order_details or [])
        }
        if line_types == {"design_service"}:
            return "Diseño previo"
        if line_types == {"physical"}:
            return "Reja física"
        return "—"

    @property
    def work_order_action(self):
        """Virtual Flask-Admin detail column used for the internal work-order action."""
        return None

    @property
    def delivery_receipt_action(self):
        """Virtual Flask-Admin detail column for the read-only delivery receipt."""
        return None

    @property
    def delivery_history_summary(self):
        rows = []
        for change in self.delivery_date_changes:
            previous = change.previous_date.isoformat() if change.previous_date else 'sin fecha'
            current = change.new_date.isoformat() if change.new_date else 'sin fecha'
            reason = f' ({change.reason})' if change.reason else ''
            moment = change.changed_at.isoformat(sep=' ', timespec='minutes')
            rows.append(f'{moment}: {previous} -> {current}{reason}')
        return '\n'.join(rows) or 'Sin modificaciones de fecha'

    def __repr__(self):
        return f'<Order {self.id} by User {self.user_id}>'

    def serialize(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "order_date": self.order_date,
            "total_amount": self.total_amount,
            "invoice_number": self.invoice_number,
            "locator": self.locator,
            "order_status": self.order_status,
            "estimated_delivery_at": self.estimated_delivery_at.isoformat() if self.estimated_delivery_at else None,
            "estimated_delivery_note": self.estimated_delivery_note,
            "order_details": [detail.serialize() for detail in self.order_details]
        }

        
    @staticmethod
    def generate_next_invoice_number():
        from datetime import datetime
        from flask import current_app

        now = datetime.now()
        month_str = now.strftime('%b').upper()   # NOV
        year_str = now.strftime('%Y')            # 2025

        # Nuevo prefijo compacto: NOV2025
        prefix = f"{month_str}{year_str}"

        for attempt in range(3):
            try:
                # Buscar el mayor correlativo del mes/año actual
                last_number_query = db.session.execute(
                    f"""
                    SELECT MAX(CAST(SUBSTRING(invoice_number, '([0-9]{{3}})$') AS INTEGER)) AS last_number
                    FROM (
                        SELECT invoice_number FROM invoices WHERE invoice_number LIKE '{prefix}%'
                        UNION ALL
                        SELECT invoice_number FROM orders WHERE invoice_number LIKE '{prefix}%'
                    ) AS combined;
                    """
                ).scalar()

                next_number = (last_number_query or 0) + 1

                # Formato final: NOV2025002
                invoice_number = f"{prefix}{next_number:03d}"

                # Verificación de colisiones (extra seguridad)
                exists_invoice = db.session.query(Invoices).filter_by(invoice_number=invoice_number).first()
                exists_order = db.session.query(Orders).filter_by(invoice_number=invoice_number).first()

                if exists_invoice or exists_order:
                    current_app.logger.warning(
                        f"Intento {attempt + 1}: Número de factura duplicado detectado: {invoice_number}"
                    )
                    continue

                current_app.logger.info(f"Número de factura generado: {invoice_number}")
                return invoice_number

            except Exception as e:
                current_app.logger.error(f"Error generando número de factura: {str(e)}")

        raise Exception("Failed to generate a unique invoice number after 3 attempts")


    @staticmethod
    def generate_locator():
        letters = ''.join(random.choices(string.ascii_uppercase, k=2))
        numbers = ''.join(random.choices(string.digits, k=4))
        return f"{letters}{numbers}"


class OrderDeliveryDateChange(db.Model):
    __tablename__ = 'order_delivery_date_change'

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=False, index=True)
    previous_date = db.Column(db.Date, nullable=True)
    new_date = db.Column(db.Date, nullable=True)
    changed_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    reason = db.Column(db.String(255), nullable=True)
    source = db.Column(db.String(40), nullable=False)
    actor = db.Column(db.String(255), nullable=True)
    order = db.relationship('Orders', back_populates='delivery_date_changes')


class CheckoutSessions(db.Model):
    __tablename__ = "checkout_sessions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=True, unique=True)
    design_request_id = db.Column(db.Integer, db.ForeignKey("design_requests.id"), nullable=True, index=True)
    payment_intent_id = db.Column(db.String(255), nullable=True, unique=True, index=True)
    payment_provider = db.Column(db.String(50), nullable=False, default="stripe")
    provider_order_id = db.Column(db.String(255), nullable=True, index=True)
    provider_capture_id = db.Column(db.String(255), nullable=True, index=True)
    provider_status = db.Column(db.String(100), nullable=True)
    public_checkout_token = db.Column(db.String(64), nullable=False, unique=True, index=True)
    idempotency_key = db.Column(db.String(255), nullable=True, index=True)
    status = db.Column(db.String(50), nullable=False, default="pending_payment")
    subtotal = db.Column(db.Float, nullable=False, default=0.0)
    shipping_cost = db.Column(db.Float, nullable=False, default=0.0)
    discount_code = db.Column(db.String(50), nullable=True)
    discount_percent = db.Column(db.Float, nullable=False, default=0.0)
    discount_amount = db.Column(db.Float, nullable=False, default=0.0)
    total_amount = db.Column(db.Float, nullable=False, default=0.0)
    quote_snapshot = db.Column(db.JSON, nullable=False)
    delivery_estimate_snapshot = db.Column(db.JSON, nullable=True)
    customer_snapshot = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now()
    )

    user = db.relationship('Users', backref='checkout_sessions', lazy=True)
    order = db.relationship('Orders', backref=db.backref('checkout_session', uselist=False), lazy=True)
    design_request = db.relationship("DesignRequest", backref="checkout_sessions", lazy=True)
    confirmed_order_context = db.relationship(
        "ConfirmedOrderContext",
        back_populates="source_checkout_session",
        uselist=False,
    )

    @staticmethod
    def generate_public_checkout_token():
        return uuid.uuid4().hex

    def __repr__(self):
        provider_ref = self.payment_intent_id or self.provider_order_id or self.public_checkout_token
        return f'<CheckoutSession {self.id}: {self.payment_provider} {provider_ref}>'

    def serialize(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "order_id": self.order_id,
            "payment_intent_id": self.payment_intent_id,
            "payment_provider": self.payment_provider,
            "provider_order_id": self.provider_order_id,
            "provider_capture_id": self.provider_capture_id,
            "provider_status": self.provider_status,
            "public_checkout_token": self.public_checkout_token,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "subtotal": self.subtotal,
            "shipping_cost": self.shipping_cost,
            "discount_code": self.discount_code,
            "discount_percent": self.discount_percent,
            "discount_amount": self.discount_amount,
            "total_amount": self.total_amount,
            "quote_snapshot": self.quote_snapshot,
            "customer_snapshot": self.customer_snapshot,
            "created_at": self.created_at,
            "updated_at": self.updated_at
        }


class ConfirmedOrderContext(db.Model):
    """Immutable canonical confirmation data for one newly created order."""

    __tablename__ = "confirmed_order_contexts"
    __table_args__ = (
        db.CheckConstraint(
            "source IN ('web_checkout', 'admin_external')",
            name="ck_confirmed_order_contexts_source_valid",
        ),
        db.CheckConstraint(
            "payment_method IN ('stripe', 'paypal', 'bank_transfer', 'cash', 'external_other')",
            name="ck_confirmed_order_contexts_payment_method_valid",
        ),
        db.CheckConstraint(
            "payment_status = 'confirmed'",
            name="ck_confirmed_order_contexts_payment_status_confirmed",
        ),
        db.CheckConstraint(
            "currency = 'EUR'",
            name="ck_confirmed_order_contexts_currency_eur",
        ),
        db.CheckConstraint(
            "payment_amount >= 0",
            name="ck_confirmed_order_contexts_payment_amount_nonnegative",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False, unique=True)
    source = db.Column(db.String(30), nullable=False, default="web_checkout", server_default="web_checkout")
    quote_snapshot = db.Column(db.JSON, nullable=False)
    customer_snapshot = db.Column(db.JSON, nullable=False)
    payment_method = db.Column(db.String(50), nullable=False)
    payment_status = db.Column(
        db.String(30),
        nullable=False,
        default="confirmed",
        server_default="confirmed",
    )
    payment_reference = db.Column(db.String(255), nullable=True)
    provider_identifiers = db.Column(db.JSON, nullable=True)
    payment_confirmed_at = db.Column(db.DateTime, nullable=True)
    payment_amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False, default="EUR", server_default="EUR")
    confirmed_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    confirmed_by = db.Column(db.String(255), nullable=True)
    source_checkout_session_id = db.Column(
        db.Integer,
        db.ForeignKey("checkout_sessions.id"),
        nullable=True,
        unique=True,
    )
    # Reserved for the later manual-order draft model, which does not exist in this hito.
    source_manual_draft_id = db.Column(
        db.Integer,
        db.ForeignKey("manual_order_drafts.id"),
        nullable=True,
        unique=True,
    )
    internal_note = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    order = db.relationship("Orders", back_populates="confirmed_order_context")
    source_checkout_session = db.relationship(
        "CheckoutSessions",
        back_populates="confirmed_order_context",
    )
    source_manual_draft = db.relationship(
        "ManualOrderDraft",
        back_populates="confirmed_order_context",
        foreign_keys="ConfirmedOrderContext.source_manual_draft_id",
    )

    def __repr__(self):
        return f"<ConfirmedOrderContext {self.id} for Order {self.order_id}>"


@event.listens_for(ConfirmedOrderContext, "before_update")
def prevent_confirmed_order_context_mutation(mapper, connection, target):
    """A confirmed context is a historical record, not an editable order draft."""
    from sqlalchemy import inspect

    immutable_fields = (
        "order_id",
        "source",
        "quote_snapshot",
        "customer_snapshot",
        "payment_method",
        "payment_status",
        "payment_reference",
        "provider_identifiers",
        "payment_confirmed_at",
        "payment_amount",
        "currency",
        "confirmed_at",
        "confirmed_by",
        "source_checkout_session_id",
        "source_manual_draft_id",
        "internal_note",
        "created_at",
    )
    inspection = inspect(target)
    if any(inspection.attrs[field].history.has_changes() for field in immutable_fields):
        raise ValueError("El contexto de pedido confirmado es inmutable.")


class CustomerPhotoRequest(db.Model):
    __tablename__ = "customer_photo_requests"
    __table_args__ = (
        db.CheckConstraint("mode IN ('free', 'incentive')", name="ck_customer_photo_requests_mode"),
        db.CheckConstraint(
            "status IN ('offered', 'received', 'approved', 'rejected', 'refund_pending', 'revoked')",
            name="ck_customer_photo_requests_status",
        ),
        db.CheckConstraint(
            "(mode = 'free' AND offered_amount = 0 AND NOT is_simulation) OR "
            "(mode = 'incentive' AND is_simulation AND offered_amount = 0) OR "
            "(mode = 'incentive' AND NOT is_simulation AND offered_amount = 20)",
            name="ck_customer_photo_requests_amount",
        ),
        db.CheckConstraint(
            "NOT is_simulation OR status != 'refund_pending'",
            name="ck_customer_photo_requests_simulation_no_refund",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False, unique=True)
    mode = db.Column(db.String(20), nullable=False)
    offered_amount = db.Column(db.Numeric(12, 2), nullable=False)
    is_simulation = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    status = db.Column(db.String(20), nullable=False, default="offered")
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    token_expires_at = db.Column(db.DateTime, nullable=False)
    actual_delivery_on = db.Column(db.Date, nullable=True)
    participation_deadline_on = db.Column(db.Date, nullable=True)
    token_revoked_at = db.Column(db.DateTime, nullable=True)
    terms_version = db.Column(db.String(50), nullable=False)
    terms_text = db.Column(db.Text, nullable=False)
    terms_url = db.Column(db.String(500), nullable=True)
    offered_consent_text = db.Column(db.Text, nullable=False)
    email_options = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    email_sent_at = db.Column(db.DateTime, nullable=True)
    email_failed_at = db.Column(db.DateTime, nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    reviewed_by = db.Column(db.String(255), nullable=True)
    review_note = db.Column(db.Text, nullable=True)
    commercial_consent = db.Column(db.Boolean, nullable=True)
    consent_text = db.Column(db.Text, nullable=True)
    consent_version = db.Column(db.String(50), nullable=True)
    consent_at = db.Column(db.DateTime, nullable=True)
    consent_evidence = db.Column(db.JSON, nullable=True)
    consent_revoked_at = db.Column(db.DateTime, nullable=True)
    photo_count = db.Column(db.Integer, nullable=True)
    delivery_status = db.Column(db.String(20), nullable=True)
    delivery_attempt_id = db.Column(db.String(32), nullable=True, unique=True)
    delivery_started_at = db.Column(db.DateTime, nullable=True)
    delivery_message_id = db.Column(db.String(255), nullable=True)
    mailbox_confirmed_at = db.Column(db.DateTime, nullable=True)
    mailbox_confirmed_by = db.Column(db.String(255), nullable=True)
    receipt_accredited_on = db.Column(db.Date, nullable=True)

    order = db.relationship("Orders", back_populates="customer_photo_request")
    images = db.relationship("CustomerPhotoImage", back_populates="request", lazy=True)
    upload_attempts = db.relationship("CustomerPhotoUploadAttempt", back_populates="request", lazy=True)
    followup_notes = db.relationship("CustomerPhotoFollowupNote", back_populates="request", lazy=True, order_by="CustomerPhotoFollowupNote.id")


class CustomerPhotoPromotionOptOut(db.Model):
    __tablename__ = "customer_photo_promotion_opt_outs"

    email_hash = db.Column(db.String(64), primary_key=True)
    source = db.Column(db.String(20), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())


class CustomerPhotoFollowupNote(db.Model):
    __tablename__ = "customer_photo_followup_notes"
    __table_args__ = (
        db.CheckConstraint("kind IN ('correction_requested', 'correction_received')", name="ck_customer_photo_followup_notes_kind"),
    )

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("customer_photo_requests.id"), nullable=False, index=True)
    kind = db.Column(db.String(32), nullable=False)
    note = db.Column(db.Text, nullable=False)
    received_on = db.Column(db.Date, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    created_by = db.Column(db.String(255), nullable=False)
    request = db.relationship("CustomerPhotoRequest", back_populates="followup_notes")


class CustomerPhotoImage(db.Model):
    __tablename__ = "customer_photo_images"
    __table_args__ = (
        db.UniqueConstraint("request_id", "sha256", name="uq_customer_photo_images_hash"),
    )

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("customer_photo_requests.id"), nullable=False, index=True,
    )
    storage_key = db.Column(db.String(255), nullable=False, unique=True)
    mime_type = db.Column(db.String(30), nullable=False)
    file_size = db.Column(db.Integer, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    review_status = db.Column(db.String(20), nullable=False, default="pending")

    request = db.relationship("CustomerPhotoRequest", back_populates="images")


class CustomerPhotoUploadAttempt(db.Model):
    __tablename__ = "customer_photo_upload_attempts"

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("customer_photo_requests.id"), nullable=False, index=True,
    )
    storage_key = db.Column(db.String(255), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now(), index=True)

    request = db.relationship("CustomerPhotoRequest", back_populates="upload_attempts")


class CustomerPhotoRateLimit(db.Model):
    __tablename__ = "customer_photo_rate_limits"

    bucket_key = db.Column(db.String(64), primary_key=True)
    window_started_at = db.Column(db.DateTime, nullable=False)
    hits = db.Column(db.Integer, nullable=False)


class ManualOrderDraft(db.Model):
    """Mutable physical-order input that exists before a canonical Order."""

    __tablename__ = "manual_order_drafts"
    __table_args__ = (
        db.CheckConstraint(
            "status IN ('draft', 'issued', 'cancelled')",
            name="ck_manual_order_drafts_status_valid",
        ),
        db.CheckConstraint(
            "payment_method IS NULL OR payment_method IN "
            "('bank_transfer', 'cash', 'external_other')",
            name="ck_manual_order_drafts_payment_method_valid",
        ),
        db.CheckConstraint(
            "customer_mode IN ('registered_user', 'manual_customer')",
            name="ck_manual_order_drafts_customer_mode_valid",
        ),
        db.CheckConstraint(
            "(customer_mode = 'registered_user' AND user_id IS NOT NULL) OR "
            "(customer_mode = 'manual_customer' AND user_id IS NULL)",
            name="ck_manual_order_drafts_customer_mode_user",
        ),
        db.UniqueConstraint("issuance_key", name="uq_manual_order_drafts_issuance_key"),
        db.UniqueConstraint("issued_order_id", name="uq_manual_order_drafts_issued_order_id"),
        db.Index("ix_manual_order_drafts_user_status", "user_id", "status"),
    )

    STATUS_DRAFT = "draft"
    STATUS_ISSUED = "issued"
    STATUS_CANCELLED = "cancelled"
    CUSTOMER_MODE_REGISTERED_USER = "registered_user"
    CUSTOMER_MODE_MANUAL_CUSTOMER = "manual_customer"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    customer_mode = db.Column(
        db.String(24),
        nullable=False,
        default=CUSTOMER_MODE_REGISTERED_USER,
        server_default=CUSTOMER_MODE_REGISTERED_USER,
    )
    status = db.Column(
        db.String(20),
        nullable=False,
        default=STATUS_DRAFT,
        server_default=STATUS_DRAFT,
    )
    customer_draft = db.Column(db.JSON, nullable=True)
    discount_code = db.Column(db.String(50), nullable=True)
    estimated_delivery_at = db.Column(db.Date, nullable=True)
    estimated_delivery_note = db.Column(db.String(255), nullable=True)
    payment_method = db.Column(db.String(50), nullable=True)
    payment_reference = db.Column(db.String(255), nullable=True)
    payment_confirmed_at = db.Column(db.DateTime, nullable=True)
    payment_note = db.Column(db.Text, nullable=True)
    internal_note = db.Column(db.Text, nullable=True)
    # Mutable review cache only; the confirmed context becomes fiscal authority.
    last_quote_snapshot = db.Column(db.JSON, nullable=True)
    quote_fingerprint = db.Column(db.String(64), nullable=True)
    issuance_key = db.Column(db.String(36), nullable=True)
    issued_order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=True)
    created_by = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    user = db.relationship(
        "Users",
        backref=db.backref("manual_order_drafts", lazy=True),
        lazy=True,
    )
    issued_order = db.relationship("Orders", foreign_keys=[issued_order_id], lazy=True)
    lines = db.relationship(
        "ManualOrderDraftLine",
        back_populates="draft",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ManualOrderDraftLine.position",
    )
    confirmed_order_context = db.relationship(
        "ConfirmedOrderContext",
        back_populates="source_manual_draft",
        uselist=False,
        foreign_keys=[ConfirmedOrderContext.source_manual_draft_id],
    )

    @property
    def is_editable(self):
        return self.status == self.STATUS_DRAFT and self.issued_order_id is None

    @property
    def is_issued(self):
        return self.status == self.STATUS_ISSUED

    @property
    def is_cancelled(self):
        return self.status == self.STATUS_CANCELLED

    @property
    def customer_email(self):
        """Show the draft contact while the confirmed context remains the final authority."""
        customer_draft = self.customer_draft if isinstance(self.customer_draft, dict) else {}
        email = customer_draft.get("email")
        if isinstance(email, str) and email.strip():
            return email.strip()
        user = getattr(self, "user", None)
        return getattr(user, "email", None)

    def __repr__(self):
        return f"<ManualOrderDraft {self.id} {self.status}>"


class ManualOrderDraftLine(db.Model):
    """One mutable physical configuration before the authoritative quote."""

    __tablename__ = "manual_order_draft_lines"
    __table_args__ = (
        db.UniqueConstraint("draft_id", "position", name="uq_manual_order_draft_lines_position"),
        db.CheckConstraint(
            "quantity > 0",
            name="ck_manual_order_draft_lines_quantity_positive",
        ),
        db.CheckConstraint(
            "position >= 0",
            name="ck_manual_order_draft_lines_position_nonnegative",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    draft_id = db.Column(
        db.Integer,
        db.ForeignKey("manual_order_drafts.id", ondelete="CASCADE"),
        nullable=False,
    )
    position = db.Column(db.Integer, nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    alto = db.Column(db.Float, nullable=True)
    ancho = db.Column(db.Float, nullable=True)
    anclaje = db.Column(db.String(50), nullable=True)
    color = db.Column(db.String(50), nullable=True)
    screw_option = db.Column(db.String(20), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    draft = db.relationship("ManualOrderDraft", back_populates="lines", lazy=True)
    product = db.relationship(
        "Products",
        backref=db.backref("manual_order_draft_lines", lazy=True),
        lazy=True,
    )

    def __repr__(self):
        return f"<ManualOrderDraftLine {self.id} draft={self.draft_id}>"


class OrderDetails(db.Model):
    __tablename__ = "order_details"
    __table_args__ = (
        db.CheckConstraint(
            "line_type IN ('physical', 'design_service')",
            name="ck_order_details_line_type_valid",
        ),
    )
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    line_type = db.Column(
        db.String(24),
        nullable=False,
        default="physical",
        server_default="physical",
    )
    alto = db.Column(db.Float, nullable=True)  
    ancho = db.Column(db.Float, nullable=True)  
    anclaje = db.Column(db.String(50), nullable=True)  
    color = db.Column(db.String(50), nullable=True) 
    screw_option = db.Column(db.String(20), nullable=False, default="standard")
    screw_length_mm = db.Column(db.Integer, nullable=True)
    screw_supplement = db.Column(db.Float, nullable=False, default=0.0)
    precio_total = db.Column(db.Float, nullable=False)  
    firstname = db.Column(db.String(100), nullable=True)
    lastname = db.Column(db.String(100), nullable=True)
    shipping_address = db.Column(db.String(200), nullable=True)
    shipping_city = db.Column(db.String(100), nullable=True)
    shipping_postal_code = db.Column(db.String(20), nullable=True)
    billing_address = db.Column(db.String(200), nullable=True)
    billing_city = db.Column(db.String(100), nullable=True)
    billing_postal_code = db.Column(db.String(20), nullable=True)
    shipping_type = db.Column(db.String(10), nullable=True)
    shipping_cost = db.Column(db.Float, nullable=True)
    CIF = db.Column(db.String(20), nullable=True)
    product = db.relationship('Products', backref='order_details', lazy=True)  

    @property
    def line_type_label(self):
        return "Diseño previo" if self.line_type == "design_service" else "Reja física"

    def __repr__(self):
        return f'<OrderDetail {self.id}: Order {self.order_id} - Product {self.product_id}>'
    def serialize(self):
        if self.line_type == "design_service":
            return {
                "id": self.id,
                "order_id": self.order_id,
                "product_id": self.product_id,
                "quantity": self.quantity,
                "line_type": self.line_type,
                "alto": self.alto,
                "ancho": self.ancho,
                "precio_total": self.precio_total,
                "locator": self.order.locator if self.order else None,
                "invoice_number": self.order.invoice_number if self.order else None,
            }
        screw_configuration = _serialize_screw_configuration(
            self.anclaje,
            self.screw_option,
            self.screw_length_mm,
            self.screw_supplement,
        )
        return {
            "id": self.id,
            "order_id": self.order_id,
            "product_id": self.product_id,
            "quantity": self.quantity,
            "line_type": self.line_type,
            "alto": self.alto,
            "ancho": self.ancho,
            "anclaje": self.anclaje,
            "color": self.color,
            **screw_configuration,
            "precio_total": self.precio_total,
            "locator": self.order.locator if self.order else None,
            "invoice_number": self.order.invoice_number if self.order else None,
            "estimated_delivery_at": self.order.estimated_delivery_at.isoformat() if self.order and self.order.estimated_delivery_at else None,
            "firstname": self.firstname,
            "lastname": self.lastname,
            "shipping_address": self.shipping_address,
            "shipping_city": self.shipping_city,
            "shipping_postal_code": self.shipping_postal_code,
            "billing_address": self.billing_address,
            "billing_city": self.billing_city,
            "billing_postal_code": self.billing_postal_code,
            "CIF": self.CIF,
            "shipping_type": self.shipping_type,
            "shipping_cost": self.shipping_cost
        }


class PaintConsumptionConfig(db.Model):
    __tablename__ = "paint_consumption_config"
    __table_args__ = (
        db.CheckConstraint("id = 1", name="ck_paint_consumption_singleton"),
        db.CheckConstraint(
            "enamel_liters_per_unit > 0 AND primer_liters_per_unit > 0",
            name="ck_paint_consumption_rates_positive",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    enamel_liters_per_unit = db.Column(db.Numeric(8, 3), nullable=False, default=Decimal("0.600"))
    primer_liters_per_unit = db.Column(db.Numeric(8, 3), nullable=False, default=Decimal("0.600"))
    automatic_consumption_enabled = db.Column(db.Boolean, nullable=False, default=False)
    preferred_primer_reference_id = db.Column(db.Integer, db.ForeignKey("paint_references.id", ondelete="SET NULL"), nullable=True)


class PaintReference(db.Model):
    __tablename__ = "paint_references"
    __table_args__ = (
        db.CheckConstraint("purchase_format_liters > 0", name="ck_paint_reference_format_positive"),
        db.CheckConstraint("minimum_stock_liters >= 0", name="ck_paint_reference_minimum_nonnegative"),
    )

    id = db.Column(db.Integer, primary_key=True)
    brand_range = db.Column(db.String(120), nullable=False)
    color_name = db.Column(db.String(120), nullable=False)
    ral_code = db.Column(db.String(30), nullable=True)
    finish = db.Column(db.String(80), nullable=False)
    texture = db.Column(db.String(80), nullable=False)
    paint_type = db.Column(db.String(80), nullable=False)
    category = db.Column(db.String(80), nullable=False)
    purchase_format_liters = db.Column(db.Numeric(12, 3), nullable=False)
    minimum_stock_liters = db.Column(db.Numeric(12, 3), nullable=False, default=0)
    supplier = db.Column(db.String(160), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    color_links = db.relationship("PaintColorLink", back_populates="reference")
    movements = db.relationship("PaintMovement", back_populates="reference")

    def __str__(self):
        return f"{self.brand_range} · {self.color_name} · {self.finish}"


class PaintColorLink(db.Model):
    __tablename__ = "paint_color_links"
    __table_args__ = (
        db.UniqueConstraint("reference_id", "commercial_color_code", name="uq_paint_color_link_reference_code"),
        db.Index("uq_paint_color_preferred", "commercial_color_code", unique=True,
                 postgresql_where=db.text("is_preferred"), sqlite_where=db.text("is_preferred")),
    )

    id = db.Column(db.Integer, primary_key=True)
    reference_id = db.Column(db.Integer, db.ForeignKey("paint_references.id", ondelete="RESTRICT"), nullable=False)
    commercial_color_code = db.Column(db.String(50), nullable=False)
    is_preferred = db.Column(db.Boolean, nullable=False, default=False)
    reference = db.relationship("PaintReference", back_populates="color_links")


class PaintMovement(db.Model):
    __tablename__ = "paint_movements"
    __table_args__ = (
        db.Index("uq_paint_movements_request_key", "request_key", unique=True),
        db.CheckConstraint("quantity_liters <> 0", name="ck_paint_movement_nonzero"),
        db.CheckConstraint(
            "(movement_type IN ('initial', 'purchase') AND quantity_liters > 0) OR "
            "(movement_type IN ('consumption', 'loss') AND quantity_liters < 0) OR "
            "(movement_type = 'adjustment' AND quantity_liters <> 0)",
            name="ck_paint_movement_direction",
        ),
        db.CheckConstraint("acquisition_cost IS NULL OR acquisition_cost >= 0", name="ck_paint_movement_cost_nonnegative"),
    )

    id = db.Column(db.Integer, primary_key=True)
    reference_id = db.Column(db.Integer, db.ForeignKey("paint_references.id", ondelete="RESTRICT"), nullable=False)
    movement_type = db.Column(db.String(24), nullable=False)
    quantity_liters = db.Column(db.Numeric(12, 3), nullable=False)
    occurred_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    reason = db.Column(db.String(255), nullable=False)
    acquisition_cost = db.Column(db.Numeric(12, 2), nullable=True)
    purchase_supplier = db.Column(db.String(160), nullable=True)
    purchase_invoice_number = db.Column(db.String(100), nullable=True)
    request_key = db.Column(db.String(64), nullable=True)
    reference = db.relationship("PaintReference", back_populates="movements")


class PaintValuationEntry(db.Model):
    """Immutable economic delta; physical liters remain in PaintMovement."""

    __tablename__ = "paint_valuation_entries"
    __table_args__ = (
        db.CheckConstraint("kind IN ('movement', 'opening', 'correction', 'reclassify')", name="ck_paint_valuation_kind"),
        db.UniqueConstraint("movement_id", name="uq_paint_valuation_movement"),
        db.UniqueConstraint("request_key", name="uq_paint_valuation_request_key"),
    )

    id = db.Column(db.Integer, primary_key=True)
    reference_id = db.Column(db.Integer, db.ForeignKey("paint_references.id", ondelete="RESTRICT"), nullable=False)
    movement_id = db.Column(db.Integer, db.ForeignKey("paint_movements.id", ondelete="RESTRICT"), nullable=True)
    kind = db.Column(db.String(16), nullable=False)
    accredited_liters_delta = db.Column(db.Numeric(12, 3), nullable=False, default=0)
    estimated_liters_delta = db.Column(db.Numeric(12, 3), nullable=False, default=0)
    accredited_value_delta = db.Column(db.Numeric(16, 6), nullable=False, default=0)
    estimated_value_delta = db.Column(db.Numeric(16, 6), nullable=False, default=0)
    reason = db.Column(db.String(255), nullable=False)
    request_key = db.Column(db.String(64), nullable=True)
    occurred_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    reference = db.relationship("PaintReference")
    movement = db.relationship("PaintMovement")


class PaintWorkSession(db.Model):
    __tablename__ = "paint_work_sessions"
    __table_args__ = (
        db.CheckConstraint("treatment IN ('primer', 'enamel')", name="ck_paint_work_session_treatment"),
        db.CheckConstraint("kind IN ('work', 'correction')", name="ck_paint_work_session_kind"),
        db.CheckConstraint("(kind = 'work' AND corrected_session_id IS NULL) OR (kind = 'correction' AND corrected_session_id IS NOT NULL)", name="ck_paint_work_session_correction_consistency"),
        db.UniqueConstraint("request_key", name="uq_paint_work_session_request_key"),
        db.CheckConstraint("source IN ('legacy', 'manual', 'automatic')", name="ck_paint_work_session_source"),
        db.CheckConstraint("liters_basis IN ('unknown', 'actual', 'estimated')", name="ck_paint_work_session_liters_basis"),
    )

    id = db.Column(db.Integer, primary_key=True)
    treatment = db.Column(db.String(12), nullable=False)
    kind = db.Column(db.String(12), nullable=False, default="work")
    request_key = db.Column(db.String(64), nullable=False)
    actor = db.Column(db.String(100), nullable=False)
    note = db.Column(db.String(255), nullable=False)
    source = db.Column(db.String(12), nullable=False, default="manual")
    liters_basis = db.Column(db.String(12), nullable=False, default="actual")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    corrected_session_id = db.Column(db.Integer, db.ForeignKey("paint_work_sessions.id"), nullable=True)
    lines = db.relationship("PaintWorkSessionLine", back_populates="session", order_by="PaintWorkSessionLine.id")
    movement_links = db.relationship("PaintWorkSessionMovement", back_populates="session")


class PaintWorkSessionLine(db.Model):
    __tablename__ = "paint_work_session_lines"
    __table_args__ = (
        db.UniqueConstraint("session_id", "order_detail_id", name="uq_paint_session_line_detail"),
        db.CheckConstraint("units_delta <> 0", name="ck_paint_session_line_units_nonzero"),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("paint_work_sessions.id", ondelete="RESTRICT"), nullable=False)
    order_detail_id = db.Column(db.Integer, db.ForeignKey("order_details.id", ondelete="RESTRICT"), nullable=False)
    units_delta = db.Column(db.Integer, nullable=False)
    session = db.relationship("PaintWorkSession", back_populates="lines")
    order_detail = db.relationship("OrderDetails")


class PaintWorkSessionMovement(db.Model):
    __tablename__ = "paint_work_session_movements"
    __table_args__ = (
        db.UniqueConstraint("movement_id", name="uq_paint_session_movement_once"),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("paint_work_sessions.id", ondelete="RESTRICT"), nullable=False)
    movement_id = db.Column(db.Integer, db.ForeignKey("paint_movements.id", ondelete="RESTRICT"), nullable=False)
    session = db.relationship("PaintWorkSession", back_populates="movement_links")
    movement = db.relationship("PaintMovement")


class PaintAutoConsumptionIssue(db.Model):
    __tablename__ = "paint_auto_consumption_issues"
    __table_args__ = (
        db.UniqueConstraint("order_id", "treatment", "color_code", name="uq_paint_auto_issue_order_treatment_color"),
        db.CheckConstraint("treatment IN ('primer', 'enamel')", name="ck_paint_auto_issue_treatment"),
    )

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False)
    treatment = db.Column(db.String(12), nullable=False)
    color_code = db.Column(db.String(50), nullable=False, default="")
    reason = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    resolved_at = db.Column(db.DateTime(timezone=True), nullable=True)


@event.listens_for(PaintWorkSession, "before_update")
@event.listens_for(PaintWorkSession, "before_delete")
@event.listens_for(PaintWorkSessionLine, "before_update")
@event.listens_for(PaintWorkSessionLine, "before_delete")
@event.listens_for(PaintWorkSessionMovement, "before_update")
@event.listens_for(PaintWorkSessionMovement, "before_delete")
def prevent_paint_work_history_mutation(mapper, connection, target):
    raise ValueError("Paint work history is immutable; record a correction instead.")


@event.listens_for(PaintMovement, "before_update")
@event.listens_for(PaintMovement, "before_delete")
@event.listens_for(PaintValuationEntry, "before_update")
@event.listens_for(PaintValuationEntry, "before_delete")
def prevent_paint_movement_mutation(mapper, connection, target):
    raise ValueError("Paint movements are immutable; record a correcting movement instead.")


class WorkOrder(db.Model):
    """Immutable manufacturing snapshot plus mutable internal workshop observations."""

    __tablename__ = "work_orders"
    __table_args__ = (
        db.CheckConstraint(
            "schema_version > 0",
            name="ck_work_orders_schema_version_positive",
        ),
        db.UniqueConstraint("order_id", name="uq_work_orders_order_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(
        db.Integer,
        db.ForeignKey("orders.id"),
        nullable=False,
    )
    schema_version = db.Column(db.Integer, nullable=False)
    snapshot = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    created_by = db.Column(db.String(100), nullable=False)
    internal_notes = db.Column(db.Text, nullable=True)
    manufactured_at = db.Column(db.DateTime, nullable=True)
    manufactured_by = db.Column(db.String(100), nullable=True)

    order = db.relationship("Orders", back_populates="work_order")

    def __repr__(self):
        return f"<WorkOrder {self.id} for Order {self.order_id}>"


@event.listens_for(WorkOrder, "before_update")
def prevent_work_order_snapshot_mutation(mapper, connection, target):
    """Observations stay editable, while the manufacturing source remains immutable."""
    from sqlalchemy import inspect

    for field_name in ("snapshot", "schema_version", "order_id", "created_by"):
        if inspect(target).attrs[field_name].history.has_changes():
            raise ValueError("El snapshot del parte de fabricación es inmutable.")


class Invoices(db.Model):
    __tablename__ = "invoices"
    __table_args__ = (
        db.Index(
            "uq_invoices_one_ordinary_per_order",
            "order_id",
            unique=True,
            postgresql_where=text("invoice_type = 'ordinary' AND order_id IS NOT NULL"),
        ),
        db.Index(
            "ix_invoices_original_invoice_id",
            "original_invoice_id",
            unique=False,
        ),
        db.CheckConstraint(
            "("
            "invoice_type IS NULL AND original_invoice_id IS NULL AND "
            "external_original_invoice_number IS NULL AND external_original_issue_date IS NULL AND "
            "rectification_type IS NULL AND rectification_reason IS NULL"
            ") OR ("
            "invoice_type = 'ordinary' AND original_invoice_id IS NULL AND "
            "external_original_invoice_number IS NULL AND external_original_issue_date IS NULL AND "
            "rectification_type IS NULL AND rectification_reason IS NULL"
            ") OR ("
            "invoice_type = 'corrective' AND rectification_type IS NOT NULL AND "
            "rectification_reason IS NOT NULL AND ((original_invoice_id IS NOT NULL AND "
            "original_invoice_id != id AND external_original_invoice_number IS NULL AND "
            "external_original_issue_date IS NULL) OR (original_invoice_id IS NULL AND "
            "external_original_invoice_number IS NOT NULL AND external_original_invoice_number <> '' AND "
            "external_original_issue_date IS NOT NULL))"
            ")",
            name="ck_invoices_rectification_consistency",
        ),
        db.CheckConstraint(
            "invoice_type IS NULL OR invoice_type IN ('ordinary', 'corrective')",
            name="ck_invoices_invoice_type_valid",
        ),
        db.CheckConstraint(
            "rectification_type IS NULL OR rectification_type IN ('differences', 'substitution')",
            name="ck_invoices_rectification_type_valid",
        ),
        db.CheckConstraint(
            "rectification_reason IS NULL OR rectification_reason IN ("
            "'invoice_error', 'return', 'price_error', 'shipping_error', 'other')",
            name="ck_invoices_rectification_reason_valid",
        ),
        db.CheckConstraint(
            "rectification_aeat_type IS NULL OR rectification_aeat_type IN "
            "('R1', 'R2', 'R3', 'R4', 'R5')",
            name="ck_invoices_rectification_aeat_type_valid",
        ),
        db.CheckConstraint(
            "rectification_aeat_type IS NULL OR invoice_type = 'corrective'",
            name="ck_invoices_rectification_aeat_type_corrective_only",
        ),
        db.CheckConstraint(
            "rectification_aeat_classified_at IS NULL OR invoice_type = 'corrective'",
            name="ck_invoices_rectification_aeat_classified_at_corrective_only",
        ),
        db.CheckConstraint(
            "rectification_aeat_classified_by IS NULL OR invoice_type = 'corrective'",
            name="ck_invoices_rectification_aeat_classified_by_corrective_only",
        ),
        db.CheckConstraint(
            "(rectification_aeat_classified_at IS NULL AND rectification_aeat_classified_by IS NULL) OR "
            "(rectification_aeat_classified_at IS NOT NULL AND rectification_aeat_classified_by IS NOT NULL)",
            name="ck_invoices_rectification_aeat_classification_audit_complete",
        ),
        db.CheckConstraint(
            "original_invoice_id IS NULL OR original_invoice_id != id",
            name="ck_invoices_original_invoice_not_self",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    invoice_number = db.Column(db.String(50), nullable=False, unique=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=True)
    invoice_type = db.Column(db.String(20), nullable=True)
    original_invoice_id = db.Column(db.Integer, db.ForeignKey('invoices.id'), nullable=True)
    external_original_invoice_number = db.Column(db.String(50), nullable=True)
    external_original_issue_date = db.Column(db.Date, nullable=True)
    rectification_type = db.Column(db.String(30), nullable=True)
    rectification_reason = db.Column(db.String(50), nullable=True)
    rectification_aeat_type = db.Column(db.String(2), nullable=True)
    rectification_aeat_classified_at = db.Column(db.DateTime, nullable=True)
    rectification_aeat_classified_by = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=db.func.current_timestamp())
    pdf_path = db.Column(db.String(255), nullable=True)
    amount = db.Column(db.Float, nullable=False)

    client_name = db.Column(db.String(255), nullable=False)
    client_address = db.Column(db.String(255), nullable=False)
    client_cif = db.Column(db.String(50), nullable=True)
    client_phone = db.Column(db.String(50), nullable=True)
    order_details = db.Column(db.JSON, nullable=False)
    invoice_snapshot = db.Column(db.JSON, nullable=True)
    invoice_snapshot_schema_version = db.Column(db.Integer, nullable=True)
    invoice_snapshot_hash = db.Column(db.String(64), nullable=True)
    issued_at = db.Column(db.DateTime, nullable=True)
    issuance_source = db.Column(db.String(50), nullable=True)
    issued_by = db.Column(db.String(255), nullable=True)
    email_status = db.Column(db.String(20), nullable=True)
    email_sent_at = db.Column(db.DateTime, nullable=True)
    email_last_error = db.Column(db.Text, nullable=True)
    email_attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    order = db.relationship('Orders', backref='invoice', lazy=True)
    original_invoice = db.relationship(
        'Invoices',
        remote_side=[id],
        foreign_keys=[original_invoice_id],
        backref=db.backref('corrective_invoices', lazy=True),
        lazy=True,
    )

    def __repr__(self):
        return f'<Invoice {self.invoice_number}>'

    @staticmethod
    def generate_next_invoice_number():
        from datetime import datetime
        now = datetime.now()
        prefix = f"{now.strftime('%b').upper()}-{now.year}-"
        last_invoice = db.session.query(Invoices.invoice_number).filter(
            Invoices.invoice_number.like(f"{prefix}%")
        ).order_by(Invoices.invoice_number.desc()).first()

        if last_invoice:
            # Extraer el último número secuencial
            last_number = int(last_invoice[0].split("-")[-1])
            next_number = last_number + 1
        else:
            next_number = 1 

        return f"{prefix}{next_number:03}"  

    def serialize_summary(self):
        return {
            "id": self.id,
            "invoice_number": self.invoice_number,
            "order_id": self.order_id,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "amount": self.amount,
        }

    def serialize_admin(self):
        sale_accounting_entry = next(
            (
                entry for entry in (self.accounting_entries or [])
                if entry.entry_type == "sale"
            ),
            None,
        )

        return {
            "id": self.id,
            "invoice_number": self.invoice_number,
            "order_id": self.order_id,
            "invoice_type": self.invoice_type,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "pdf_path": self.pdf_path,
            "pdf_available": bool(self.pdf_path),
            "amount": self.amount,
            "client_name": self.client_name,
            "client_address": self.client_address,
            "client_cif": self.client_cif,
            "client_phone": self.client_phone,
            "order_details": self.order_details,
            "invoice_snapshot_schema_version": self.invoice_snapshot_schema_version,
            "email_status": self.email_status,
            "email_sent_at": self.email_sent_at.isoformat() if self.email_sent_at else None,
            "email_attempts": self.email_attempts,
            "accounting_entry_id": sale_accounting_entry.id if sale_accounting_entry else None,
            "accounting_entry_status": sale_accounting_entry.status if sale_accounting_entry else None,
        }

    def serialize(self):
        return self.serialize_admin()


class ManualInvoiceDraft(db.Model):
    """Mutable input for an ordinary invoice or a corrective manual credit."""

    __tablename__ = "manual_invoice_drafts"
    __table_args__ = (
        db.CheckConstraint(
            "status IN ('draft', 'issued', 'cancelled')",
            name="ck_manual_invoice_drafts_status_valid",
        ),
        db.CheckConstraint(
            "currency = 'EUR'",
            name="ck_manual_invoice_drafts_currency_eur",
        ),
        db.CheckConstraint(
            "client_country_code = 'ES'",
            name="ck_manual_invoice_drafts_client_country_es",
        ),
        db.CheckConstraint(
            "document_nature IN ('ordinary', 'corrective')",
            name="ck_manual_invoice_drafts_document_nature_valid",
        ),
        db.CheckConstraint(
            "rectification_aeat_type IS NULL OR rectification_aeat_type IN ('R1', 'R4')",
            name="ck_manual_invoice_drafts_rectification_aeat_valid",
        ),
    )

    STATUS_DRAFT = "draft"
    STATUS_ISSUED = "issued"
    STATUS_CANCELLED = "cancelled"
    NATURE_ORDINARY = "ordinary"
    NATURE_CORRECTIVE = "corrective"

    id = db.Column(db.Integer, primary_key=True)
    status = db.Column(db.String(20), nullable=False, default=STATUS_DRAFT, server_default=STATUS_DRAFT)
    client_name = db.Column(db.String(255), nullable=True)
    client_tax_id = db.Column(db.String(50), nullable=True)
    client_address = db.Column(db.String(255), nullable=True)
    client_postal_code = db.Column(db.String(20), nullable=True)
    client_city = db.Column(db.String(100), nullable=True)
    client_province = db.Column(db.String(100), nullable=True)
    client_country_code = db.Column(db.String(2), nullable=False, default="ES", server_default="ES")
    client_email = db.Column(db.String(255), nullable=True)
    issue_date = db.Column(db.Date, nullable=True)
    operation_date = db.Column(db.Date, nullable=True)
    external_reference = db.Column(db.String(255), nullable=True)
    internal_notes = db.Column(db.Text, nullable=True)
    currency = db.Column(db.String(3), nullable=False, default="EUR", server_default="EUR")
    document_nature = db.Column(db.String(20), nullable=False, default=NATURE_ORDINARY, server_default=NATURE_ORDINARY)
    original_invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=True)
    external_original_invoice_number = db.Column(db.String(50), nullable=True)
    external_original_issue_date = db.Column(db.Date, nullable=True)
    rectification_reason = db.Column(db.String(50), nullable=True)
    rectification_aeat_type = db.Column(db.String(2), nullable=True)
    issuance_key = db.Column(db.String(36), nullable=False, unique=True, default=lambda: str(uuid.uuid4()))
    issued_invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=True, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now(), onupdate=db.func.now())
    issued_at = db.Column(db.DateTime, nullable=True)
    created_by = db.Column(db.String(255), nullable=True)
    issued_by = db.Column(db.String(255), nullable=True)

    issued_invoice = db.relationship("Invoices", foreign_keys=[issued_invoice_id], lazy=True)
    original_invoice = db.relationship("Invoices", foreign_keys=[original_invoice_id], lazy=True)
    lines = db.relationship(
        "ManualInvoiceDraftLine",
        backref="draft",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ManualInvoiceDraftLine.position",
    )

    def __repr__(self):
        return f"<ManualInvoiceDraft {self.id} {self.status}>"

    @property
    def issue_action(self):
        return self.status == self.STATUS_DRAFT and self.issued_invoice_id is None


class ManualInvoiceDraftLine(db.Model):
    """Single-tax fiscal line captured before manual invoice issuance."""

    __tablename__ = "manual_invoice_draft_lines"
    __table_args__ = (
        db.UniqueConstraint("manual_invoice_draft_id", "position", name="uq_manual_invoice_draft_lines_position"),
        db.CheckConstraint("tax_base IS NULL OR tax_base <> 0", name="ck_manual_invoice_draft_lines_tax_base_nonzero"),
        db.CheckConstraint("tax_rate >= 0", name="ck_manual_invoice_draft_lines_tax_rate_nonnegative"),
    )

    id = db.Column(db.Integer, primary_key=True)
    manual_invoice_draft_id = db.Column(
        db.Integer,
        db.ForeignKey("manual_invoice_drafts.id", ondelete="CASCADE"),
        nullable=False,
    )
    position = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    concept = db.Column(db.String(500), nullable=True)
    tax_base = db.Column(db.Numeric(12, 2), nullable=True)
    tax_rate = db.Column(db.Numeric(5, 2), nullable=True)

    def __repr__(self):
        return f"<ManualInvoiceDraftLine {self.id} draft={self.manual_invoice_draft_id}>"


class InvoiceFiscalSubmission(db.Model):
    __tablename__ = "invoice_fiscal_submissions"
    __table_args__ = (
        db.UniqueConstraint(
            "invoice_id",
            "provider",
            "attempt_number",
            name="uq_invoice_fiscal_submissions_invoice_provider_attempt",
        ),
        db.Index(
            "ix_invoice_fiscal_submissions_invoice_id",
            "invoice_id",
            unique=False,
        ),
    )

    PROVIDER_VERIFACTU = "verifactu"

    STATUS_PENDING = "PENDING"
    STATUS_SENT = "SENT"
    STATUS_ACCEPTED = "ACCEPTED"
    STATUS_REJECTED = "REJECTED"
    STATUS_FAILED = "FAILED"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey('invoices.id'), nullable=False)
    provider = db.Column(db.String(30), nullable=False, default=PROVIDER_VERIFACTU)
    status = db.Column(db.String(30), nullable=False, default=STATUS_PENDING)
    attempt_number = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now()
    )
    submitted_at = db.Column(db.DateTime, nullable=True)
    response_at = db.Column(db.DateTime, nullable=True)
    request_payload = db.Column(db.JSON, nullable=True)
    response_payload = db.Column(db.JSON, nullable=True)
    response_code = db.Column(db.String(100), nullable=True)
    response_message = db.Column(db.Text, nullable=True)
    verification_csv = db.Column(db.String(255), nullable=True)
    verification_url = db.Column(db.String(500), nullable=True)
    external_reference = db.Column(db.String(255), nullable=True)
    error_type = db.Column(db.String(100), nullable=True)
    error_detail = db.Column(db.Text, nullable=True)

    invoice = db.relationship(
        'Invoices',
        backref=db.backref('fiscal_submissions', lazy=True),
        lazy=True,
    )

    def __repr__(self):
        return (
            f'<InvoiceFiscalSubmission invoice={self.invoice_id} '
            f'provider={self.provider} attempt={self.attempt_number} '
            f'status={self.status}>'
        )


class VeriFactuRecord(db.Model):
    __tablename__ = "verifactu_records"
    __table_args__ = (
        db.UniqueConstraint(
            "invoice_id",
            "record_type",
            name="uq_verifactu_records_invoice_record_type",
        ),
        db.UniqueConstraint(
            "fingerprint",
            name="uq_verifactu_records_fingerprint",
        ),
        db.UniqueConstraint(
            "chain_key",
            "chain_sequence",
            name="uq_verifactu_records_chain_sequence",
        ),
        db.Index(
            "ix_verifactu_records_invoice_id",
            "invoice_id",
            unique=False,
        ),
        db.Index(
            "ix_verifactu_records_chain_key_sequence",
            "chain_key",
            "chain_sequence",
            unique=False,
        ),
        db.Index(
            "ix_verifactu_records_previous_record_id",
            "previous_record_id",
            unique=True,
        ),
        db.CheckConstraint(
            "previous_record_id IS NULL OR previous_record_id != id",
            name="ck_verifactu_records_previous_not_self",
        ),
        db.CheckConstraint(
            "chain_sequence IS NULL OR chain_sequence >= 1",
            name="ck_verifactu_records_chain_sequence_positive",
        ),
        db.CheckConstraint(
            "status != 'READY' OR (chain_key IS NOT NULL AND chain_sequence IS NOT NULL AND fingerprint IS NOT NULL)",
            name="ck_verifactu_records_ready_chain_complete",
        ),
        db.CheckConstraint(
            "is_first_record IS NULL OR "
            "(is_first_record = true AND previous_record_id IS NULL AND chain_sequence = 1) OR "
            "(is_first_record = false AND previous_record_id IS NOT NULL AND chain_sequence > 1)",
            name="ck_verifactu_records_first_previous_coherent",
        ),
    )

    PROVIDER_VERIFACTU = "verifactu"
    MODE_VERIFACTU = "VERI*FACTU"

    RECORD_TYPE_ALTA = "alta"
    RECORD_TYPE_ANULACION = "anulacion"

    STATUS_BUILT = "BUILT"
    STATUS_READY = "READY"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey('invoices.id'), nullable=False)
    provider = db.Column(db.String(30), nullable=False, default=PROVIDER_VERIFACTU)
    mode = db.Column(db.String(30), nullable=False, default=MODE_VERIFACTU)
    record_type = db.Column(db.String(30), nullable=False)
    status = db.Column(db.String(30), nullable=False, default=STATUS_BUILT)
    schema_version = db.Column(db.Integer, nullable=False)
    invoice_number = db.Column(db.String(50), nullable=False)
    invoice_issued_at = db.Column(db.DateTime, nullable=False)
    invoice_snapshot_hash = db.Column(db.String(64), nullable=False)
    record_payload = db.Column(db.JSON, nullable=False)
    record_payload_hash = db.Column(db.String(64), nullable=False)
    official_payload = db.Column(db.JSON, nullable=True)
    official_payload_schema_version = db.Column(db.Integer, nullable=True)
    chain_key = db.Column(db.String(300), nullable=True)
    chain_sequence = db.Column(db.Integer, nullable=True)
    fingerprint = db.Column(db.String(128), nullable=True)
    fingerprint_algorithm = db.Column(db.String(100), nullable=True)
    fingerprint_status = db.Column(db.String(30), nullable=False, default="NOT_CALCULATED")
    fingerprint_input = db.Column(db.Text, nullable=True)
    fingerprint_calculated_at = db.Column(db.DateTime, nullable=True)
    previous_record_id = db.Column(db.Integer, db.ForeignKey('verifactu_records.id'), nullable=True)
    previous_fingerprint = db.Column(db.String(128), nullable=True)
    is_first_record = db.Column(db.Boolean, nullable=True)
    system_id = db.Column(db.String(100), nullable=False)
    software_name = db.Column(db.String(120), nullable=False)
    software_version = db.Column(db.String(50), nullable=False)
    installation_id = db.Column(db.String(100), nullable=True)
    producer_name = db.Column(db.String(120), nullable=True)
    producer_tax_id = db.Column(db.String(50), nullable=True)
    generation_timestamp = db.Column(db.DateTime, nullable=True)
    generation_timezone = db.Column(db.String(50), nullable=True)
    ready_at = db.Column(db.DateTime, nullable=True)
    issuer_tax_id = db.Column(db.String(50), nullable=False)
    recipient_tax_id = db.Column(db.String(50), nullable=True)
    total_amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now()
    )

    invoice = db.relationship(
        'Invoices',
        backref=db.backref('verifactu_records', lazy=True),
        lazy=True,
    )
    previous_record = db.relationship(
        'VeriFactuRecord',
        remote_side=[id],
        lazy=True,
    )

    def __repr__(self):
        return (
            f'<VeriFactuRecord invoice={self.invoice_id} '
            f'type={self.record_type} status={self.status}>'
        )


class VeriFactuChainState(db.Model):
    __tablename__ = "verifactu_chain_states"
    __table_args__ = (
        db.UniqueConstraint(
            "chain_key",
            name="uq_verifactu_chain_states_chain_key",
        ),
        db.Index(
            "ix_verifactu_chain_states_chain_key",
            "chain_key",
            unique=False,
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    chain_key = db.Column(db.String(300), nullable=False)
    issuer_tax_id = db.Column(db.String(50), nullable=False)
    provider = db.Column(db.String(30), nullable=False, default=VeriFactuRecord.PROVIDER_VERIFACTU)
    mode = db.Column(db.String(30), nullable=False, default=VeriFactuRecord.MODE_VERIFACTU)
    system_id = db.Column(db.String(100), nullable=False)
    installation_id = db.Column(db.String(100), nullable=False)
    producer_tax_id = db.Column(db.String(50), nullable=False)
    last_record_id = db.Column(db.Integer, db.ForeignKey('verifactu_records.id'), nullable=True)
    last_fingerprint = db.Column(db.String(128), nullable=True)
    next_sequence = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now()
    )

    last_record = db.relationship(
        'VeriFactuRecord',
        foreign_keys=[last_record_id],
        lazy=True,
    )

    def __repr__(self):
        return (
            f'<VeriFactuChainState chain={self.chain_key} '
            f'next={self.next_sequence}>'
        )


class AccountingEntry(db.Model):
    __tablename__ = "accounting_entries"
    __table_args__ = (
        db.UniqueConstraint(
            "invoice_id",
            "entry_type",
            name="uq_accounting_entries_invoice_entry_type",
        ),
        db.Index(
            "ix_accounting_entries_invoice_id",
            "invoice_id",
            unique=False,
        ),
    )

    ENTRY_TYPE_SALE = "sale"

    STATUS_PENDING = "pending"
    STATUS_RECORDED = "recorded"
    STATUS_FAILED = "failed"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey('invoices.id'), nullable=False)
    entry_type = db.Column(db.String(30), nullable=False, default=ENTRY_TYPE_SALE)
    status = db.Column(db.String(30), nullable=False, default=STATUS_PENDING)
    invoice_number = db.Column(db.String(50), nullable=False)
    invoice_date = db.Column(db.Date, nullable=False)
    customer_name = db.Column(db.String(255), nullable=False)
    customer_tax_id = db.Column(db.String(50), nullable=True)
    taxable_base = db.Column(db.Numeric(12, 2), nullable=False)
    vat_amount = db.Column(db.Numeric(12, 2), nullable=False)
    total_amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    payment_provider = db.Column(db.String(30), nullable=True)
    order_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now()
    )
    recorded_at = db.Column(db.DateTime, nullable=True)
    error_message = db.Column(db.Text, nullable=True)

    invoice = db.relationship(
        'Invoices',
        backref=db.backref('accounting_entries', lazy=True),
        lazy=True,
    )

    def __repr__(self):
        return (
            f'<AccountingEntry invoice={self.invoice_id} '
            f'type={self.entry_type} status={self.status}>'
        )


class SupplierInvoice(db.Model):
    """A supplier document registered independently from sales invoices."""

    __tablename__ = "supplier_invoices"
    __table_args__ = (
        db.Index(
            "ix_supplier_invoices_supplier_tax_id_invoice_number",
            "supplier_tax_id",
            "supplier_invoice_number",
            unique=False,
        ),
        db.CheckConstraint(
            "status IN ('draft', 'needs_review', 'registered', 'cancelled')",
            name="ck_supplier_invoices_status_valid",
        ),
        db.CheckConstraint(
            "currency = 'EUR'",
            name="ck_supplier_invoices_currency_eur",
        ),
        db.CheckConstraint(
            "supplier_country_code = 'ES'",
            name="ck_supplier_invoices_country_es",
        ),
        db.CheckConstraint(
            "supplier_tax_id_type = 'NIF'",
            name="ck_supplier_invoices_tax_id_type_nif",
        ),
        db.CheckConstraint(
            "fiscal_invoice_type = 'F1'",
            name="ck_supplier_invoices_fiscal_type_f1",
        ),
        db.CheckConstraint(
            "tax_treatment = 'domestic_standard'",
            name="ck_supplier_invoices_tax_treatment_domestic_standard",
        ),
        db.CheckConstraint(
            "reception_number IS NULL OR reception_number >= 1",
            name="ck_supplier_invoices_reception_number_positive",
        ),
        db.CheckConstraint(
            "status != 'registered' OR ("
            "reception_number IS NOT NULL AND registered_at IS NOT NULL AND "
            "fiscal_snapshot IS NOT NULL AND snapshot_schema_version IN (1, 2) AND "
            "snapshot_hash IS NOT NULL"
            ")",
            name="ck_supplier_invoices_registered_snapshot_complete",
        ),
        db.CheckConstraint(
            "aeat_expense_concept_code IS NULL OR "
            "aeat_expense_concept_code IN ('G01', 'G03', 'G22', 'G24')",
            name="ck_supplier_invoices_aeat_expense_concept_code_valid",
        ),
        db.CheckConstraint(
            "expense_deductible_amount IS NULL OR expense_deductible_amount >= 0",
            name="ck_supplier_invoices_expense_deductible_amount_nonnegative",
        ),
        db.CheckConstraint(
            "(legacy_expense_classified_at IS NULL AND legacy_expense_classified_by IS NULL) OR "
            "(legacy_expense_classified_at IS NOT NULL AND legacy_expense_classified_by IS NOT NULL)",
            name="ck_supplier_invoices_legacy_expense_classification_audit_complete",
        ),
    )

    STATUS_DRAFT = "draft"
    STATUS_NEEDS_REVIEW = "needs_review"
    STATUS_REGISTERED = "registered"
    STATUS_CANCELLED = "cancelled"

    id = db.Column(db.Integer, primary_key=True)
    supplier_legal_name = db.Column(db.String(255), nullable=True)
    supplier_tax_id = db.Column(db.String(50), nullable=True)
    supplier_country_code = db.Column(db.String(2), nullable=False, default="ES", server_default="ES")
    supplier_tax_id_type = db.Column(db.String(20), nullable=False, default="NIF", server_default="NIF")
    supplier_invoice_number = db.Column(db.String(100), nullable=True)
    reception_number = db.Column(db.Integer, nullable=True, unique=True)
    issue_date = db.Column(db.Date, nullable=True)
    operation_date = db.Column(db.Date, nullable=True)
    received_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    registered_at = db.Column(db.DateTime, nullable=True)
    registered_by = db.Column(db.String(255), nullable=True)
    concept = db.Column(db.Text, nullable=True)
    currency = db.Column(db.String(3), nullable=False, default="EUR", server_default="EUR")
    total_amount = db.Column(db.Numeric(12, 2), nullable=True)

    fiscal_invoice_type = db.Column(db.String(10), nullable=False, default="F1", server_default="F1")
    tax_treatment = db.Column(
        db.String(40),
        nullable=False,
        default="domestic_standard",
        server_default="domestic_standard",
    )
    special_regime_key = db.Column(db.String(20), nullable=True)
    aeat_expense_concept_code = db.Column(db.String(3), nullable=True)
    expense_deductible_amount = db.Column(db.Numeric(12, 2), nullable=True)
    legacy_expense_classified_at = db.Column(db.DateTime, nullable=True)
    legacy_expense_classified_by = db.Column(db.String(255), nullable=True)
    legacy_expense_received_at = db.Column(db.Date, nullable=True)
    status = db.Column(db.String(30), nullable=False, default=STATUS_DRAFT, server_default=STATUS_DRAFT)
    source = db.Column(db.String(30), nullable=False, default="manual", server_default="manual")
    fiscal_snapshot = db.Column(db.JSON, nullable=True)
    snapshot_schema_version = db.Column(db.Integer, nullable=True)
    snapshot_hash = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )
    documents = db.relationship(
        "SupplierInvoiceDocument",
        back_populates="supplier_invoice",
        lazy=True,
    )

    def __repr__(self):
        return f"<SupplierInvoice id={self.id} reception={self.reception_number} status={self.status}>"


class SupplierInvoiceTaxBreakdown(db.Model):
    __tablename__ = "supplier_invoice_tax_breakdowns"
    __table_args__ = (
        db.UniqueConstraint(
            "supplier_invoice_id",
            "position",
            name="uq_supplier_invoice_tax_breakdowns_position",
        ),
        db.CheckConstraint("position >= 1", name="ck_supplier_invoice_tax_breakdowns_position_positive"),
        db.CheckConstraint("tax_base >= 0", name="ck_supplier_invoice_tax_breakdowns_tax_base_nonnegative"),
        db.CheckConstraint("tax_rate >= 0", name="ck_supplier_invoice_tax_breakdowns_tax_rate_nonnegative"),
        db.CheckConstraint("tax_amount >= 0", name="ck_supplier_invoice_tax_breakdowns_tax_amount_nonnegative"),
        db.CheckConstraint(
            "deductible_tax_amount >= 0 AND deductible_tax_amount <= tax_amount",
            name="ck_supplier_invoice_tax_breakdowns_deductible_valid",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    supplier_invoice_id = db.Column(db.Integer, db.ForeignKey("supplier_invoices.id"), nullable=False)
    position = db.Column(db.Integer, nullable=False)
    tax_base = db.Column(db.Numeric(12, 2), nullable=False)
    tax_rate = db.Column(db.Numeric(5, 2), nullable=False)
    tax_amount = db.Column(db.Numeric(12, 2), nullable=False)
    deductible_tax_amount = db.Column(db.Numeric(12, 2), nullable=False)
    supplier_invoice = db.relationship(
        "SupplierInvoice",
        backref=db.backref("tax_breakdowns", lazy=True),
        lazy=True,
    )

    def __repr__(self):
        return f"<SupplierInvoiceTaxBreakdown invoice={self.supplier_invoice_id} position={self.position}>"


class SupplierInvoiceDocument(db.Model):
    """Private source document uploaded for a supplier invoice draft."""

    __tablename__ = "supplier_invoice_documents"
    __table_args__ = (
        db.Index(
            "ix_supplier_invoice_documents_sha256",
            "sha256",
            unique=False,
        ),
        db.Index(
            "ix_supplier_invoice_documents_supplier_invoice_id",
            "supplier_invoice_id",
            unique=False,
        ),
        db.CheckConstraint(
            "storage_provider IN ('r2')",
            name="ck_supplier_invoice_documents_storage_provider_valid",
        ),
        db.CheckConstraint(
            "file_size > 0",
            name="ck_supplier_invoice_documents_file_size_positive",
        ),
        db.CheckConstraint(
            "processing_status IN ('uploaded', 'extracting', 'extracted', 'needs_review', 'failed', 'applied', 'deleting', 'delete_failed')",
            name="ck_supplier_invoice_documents_processing_status_valid",
        ),
        db.CheckConstraint(
            "sha256 <> ''",
            name="ck_supplier_invoice_documents_sha256_present",
        ),
        db.CheckConstraint(
            "storage_key <> ''",
            name="ck_supplier_invoice_documents_storage_key_present",
        ),
    )

    STATUS_UPLOADED = "uploaded"
    STATUS_EXTRACTING = "extracting"
    STATUS_EXTRACTED = "extracted"
    STATUS_NEEDS_REVIEW = "needs_review"
    STATUS_FAILED = "failed"
    STATUS_APPLIED = "applied"
    STATUS_DELETING = "deleting"
    STATUS_DELETE_FAILED = "delete_failed"

    id = db.Column(db.Integer, primary_key=True)
    supplier_invoice_id = db.Column(
        db.Integer,
        db.ForeignKey("supplier_invoices.id", ondelete="RESTRICT"),
        nullable=True,
    )
    storage_provider = db.Column(db.String(20), nullable=False)
    storage_key = db.Column(db.String(255), nullable=False, unique=True)
    original_filename = db.Column(db.String(255), nullable=False)
    mime_type = db.Column(db.String(100), nullable=False)
    file_size = db.Column(db.Integer, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    uploaded_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    uploaded_by = db.Column(db.String(255), nullable=True)
    processing_status = db.Column(
        db.String(30),
        nullable=False,
        default=STATUS_UPLOADED,
        server_default=STATUS_UPLOADED,
    )
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )
    supplier_invoice = db.relationship(
        "SupplierInvoice",
        back_populates="documents",
        lazy=True,
    )
    extractions = db.relationship(
        "SupplierInvoiceExtraction",
        back_populates="supplier_invoice_document",
        lazy=True,
    )

    def __repr__(self):
        return f"<SupplierInvoiceDocument id={self.id} invoice={self.supplier_invoice_id}>"


class SupplierInvoiceExtraction(db.Model):
    """A non-fiscal, reviewable proposal extracted from a private source document."""

    __tablename__ = "supplier_invoice_extractions"
    __table_args__ = (
        db.Index(
            "ix_supplier_invoice_extractions_document_id",
            "supplier_invoice_document_id",
            unique=False,
        ),
        db.CheckConstraint(
            "status IN ('extracting', 'extracted', 'needs_review', 'failed', 'applied')",
            name="ck_supplier_invoice_extractions_status_valid",
        ),
        db.CheckConstraint(
            "status NOT IN ('extracted', 'needs_review', 'applied') OR ("
            "extraction_payload IS NOT NULL AND payload_hash IS NOT NULL AND completed_at IS NOT NULL"
            ")",
            name="ck_supplier_invoice_extractions_completed_payload_present",
        ),
        db.CheckConstraint(
            "status != 'failed' OR completed_at IS NOT NULL",
            name="ck_supplier_invoice_extractions_failed_completed",
        ),
    )

    STATUS_EXTRACTING = "extracting"
    STATUS_EXTRACTED = "extracted"
    STATUS_NEEDS_REVIEW = "needs_review"
    STATUS_FAILED = "failed"
    STATUS_APPLIED = "applied"

    id = db.Column(db.Integer, primary_key=True)
    supplier_invoice_document_id = db.Column(
        db.Integer,
        db.ForeignKey("supplier_invoice_documents.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider = db.Column(db.String(50), nullable=False)
    extractor_version = db.Column(db.String(100), nullable=False)
    status = db.Column(db.String(30), nullable=False, default=STATUS_EXTRACTING)
    payload_schema_version = db.Column(db.Integer, nullable=False, default=1)
    extraction_payload = db.Column(db.JSON, nullable=True)
    payload_hash = db.Column(db.String(64), nullable=True)
    started_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    completed_at = db.Column(db.DateTime, nullable=True)
    error_code = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    supplier_invoice_document = db.relationship(
        "SupplierInvoiceDocument",
        back_populates="extractions",
        lazy=True,
    )

    def __repr__(self):
        return (
            f"<SupplierInvoiceExtraction id={self.id} "
            f"document={self.supplier_invoice_document_id} status={self.status}>"
        )


class SupplierInvoiceReceptionSequence(db.Model):
    """Singleton row locked while assigning internal receipt numbers."""

    __tablename__ = "supplier_invoice_reception_sequences"
    __table_args__ = (
        db.CheckConstraint("last_number >= 0", name="ck_supplier_invoice_reception_sequences_last_number_nonnegative"),
    )

    id = db.Column(db.Integer, primary_key=True)
    last_number = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )


class InvoiceSequence(db.Model):
    __tablename__ = "invoice_sequences"
    __table_args__ = (
        db.UniqueConstraint(
            "series",
            "fiscal_year",
            name="uq_invoice_sequences_series_fiscal_year",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    series = db.Column(db.String(10), nullable=False)
    fiscal_year = db.Column(db.Integer, nullable=False)
    # last_number = ultimo numero fiscal confirmado dentro de una transaccion.
    # El siguiente numero fiscal sera last_number + 1.
    last_number = db.Column(
        db.Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now()
    )

    def __repr__(self):
        return f'<InvoiceSequence {self.series}-{self.fiscal_year}: {self.last_number}>'


class Favorites(db.Model):
    __tablename__ = "favorites"

    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    producto_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)

    # 🔗 Relaciones
    usuario = db.relationship('Users', backref='favorites')
    producto = db.relationship('Products')

    def __repr__(self):
        return f'<Favorite {self.id}: User {self.usuario_id}, Product {self.producto_id}>'

    def serialize(self):
        return {
            "id": self.id,
            "usuario_id": self.usuario_id,
            "producto_id": self.producto_id
        }


class Cart(db.Model):
    __tablename__ = "cart"
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    producto_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    alto = db.Column(db.Float, nullable=True)
    ancho = db.Column(db.Float, nullable=True)
    anclaje = db.Column(db.String(50), nullable=True)
    color = db.Column(db.String(50), nullable=True)
    screw_option = db.Column(db.String(20), nullable=False, default="standard")
    screw_length_mm = db.Column(db.Integer, nullable=True)
    screw_supplement = db.Column(db.Float, nullable=False, default=0.0)
    precio_total = db.Column(db.Float, nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)  
    added_at = db.Column(db.DateTime, nullable=False)
    user = db.relationship('Users', backref='cart_items', lazy=True)
    product = db.relationship('Products', backref='cart_items', lazy=True)

    def serialize(self):
        screw_configuration = _serialize_screw_configuration(
            self.anclaje,
            self.screw_option,
            self.screw_length_mm,
            self.screw_supplement,
        )
        return {
            "id": self.id,
            "usuario_id": self.usuario_id,
            "producto_id": self.producto_id,
            "nombre": self.product.nombre,
            "descripcion": self.product.descripcion,
            "imagen": self.product.imagen,
            "slug": self.product.slug,
            "category_slug": self.product.categoria.slug if self.product.categoria else None,
            "alto": self.alto,
            "ancho": self.ancho,
            "anclaje": self.anclaje,
            "color": self.color,
            **screw_configuration,
            "precio_total": self.precio_total,
            "quantity": self.quantity,
            "added_at": self.added_at,
            "available_for_sale": self.product.available_for_sale,
        }


@event.listens_for(Products, 'before_insert')
@event.listens_for(Products, 'before_update')
def validate_product_lifecycle(mapper, connection, target):
    published = True if target.published is None else target.published
    available_for_sale = (
        True if target.available_for_sale is None else target.available_for_sale
    )
    if not published and available_for_sale:
        raise ValueError(
            "A product cannot be available for sale when it is not published."
        )


@event.listens_for(Products, 'before_insert')
@event.listens_for(Products, 'before_update')
def generate_product_slug(mapper, connection, target):
    if not target.nombre:
        return

    base = slugify(target.nombre)
    slug = base
    i = 1

    products_table = Products.__table__
    while connection.execute(
        products_table.select()
            .where(products_table.c.slug == slug)
            .where(products_table.c.id != (target.id or 0))
    ).first():
        i += 1
        slug = f"{base}-{i}"

    target.slug = slug
