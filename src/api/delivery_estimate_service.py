from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


OPENING_TYPE_FIXED = "fixed"
OPENING_TYPE_HINGED = "hinged"


class DeliveryCalendarUnavailable(ValueError):
    pass


class NextCalendarUnavailable(DeliveryCalendarUnavailable):
    pass


def madrid_today():
    return datetime.now(ZoneInfo("Europe/Madrid")).date()


def active_delivery_config(session):
    from api.models import DeliveryEstimateConfig

    configs = session.query(DeliveryEstimateConfig).filter_by(is_active=True).limit(2).all()
    if len(configs) > 1:
        raise ValueError("Hay más de una configuración de entrega activa.")
    return configs[0] if configs else None


def confirmed_holidays(session, start_year, end_year):
    from api.models import DeliveryHolidayCalendar, DeliveryNationalHoliday

    years = set(range(start_year, end_year + 1))
    calendars = session.query(DeliveryHolidayCalendar).filter(
        DeliveryHolidayCalendar.year.in_(years), DeliveryHolidayCalendar.is_complete.is_(True)
    ).all()
    if {calendar.year for calendar in calendars} != years:
        raise DeliveryCalendarUnavailable("Falta confirmar el calendario BOE de uno o más años.")
    return {
        holiday.day for holiday in session.query(DeliveryNationalHoliday).filter(
            DeliveryNationalHoliday.year.in_(years)
        ).all()
    }


def calculate_delivery_adjustments(cart_items, config=None):
    """Return authoritative calendar-day adjustments for persisted cart lines."""
    total_quantity = sum(max(int(item.quantity or 0), 0) for item in cart_items)
    has_hinged_product = any(
        getattr(getattr(item, "product", None), "opening_type", OPENING_TYPE_FIXED)
        == OPENING_TYPE_HINGED for item in cart_items
    )
    hinged_days = getattr(config, "hinged_product_days", 3)
    four_days = getattr(config, "quantity_four_to_five_days", 2)
    six_days = getattr(config, "quantity_six_or_more_days", 5)
    adjustments = []
    if has_hinged_product:
        adjustments.append({"code": "hinged_product", "days": hinged_days,
                            "message": f"+{hinged_days} días por incluir una reja abatible."})
    if total_quantity >= 6:
        adjustments.append({"code": "quantity_six_or_more", "days": six_days,
                            "message": f"+{six_days} días por cantidad del pedido."})
    elif total_quantity >= 4:
        adjustments.append({"code": "quantity_four_to_five", "days": four_days,
                            "message": f"+{four_days} días por cantidad del pedido."})
    return adjustments


def calculate_delivery_adjustment_days(cart_items, config=None):
    return sum(item["days"] for item in calculate_delivery_adjustments(cart_items, config))


def build_delivery_estimate(config, cart_items=None, today=None, include_adjustments=False,
                            *, holidays=None, calendar_years=None):
    """Retain calendar-day range; extend its end only if no delivery day exists."""
    adjustments = calculate_delivery_adjustments(cart_items or [], config)
    adjustment_days = sum(item["days"] for item in adjustments)
    current_day = today or madrid_today()
    start_date = current_day + timedelta(days=config.delivery_days + adjustment_days)
    end_date = start_date + timedelta(days=config.range_days)
    if holidays is None or calendar_years is None:
        raise DeliveryCalendarUnavailable("No se ha facilitado un calendario BOE confirmado.")
    if not set(range(start_date.year, end_date.year + 1)).issubset(calendar_years):
        raise DeliveryCalendarUnavailable("Falta confirmar el calendario BOE del intervalo.")
    while True:
        for offset in range((end_date - start_date).days, -1, -1):
            candidate = start_date + timedelta(days=offset)
            if candidate.weekday() < 5 and candidate not in holidays:
                delivery_date = candidate
                break
        else:
            end_date += timedelta(days=1)
            if end_date.year not in calendar_years:
                raise NextCalendarUnavailable("Falta confirmar el calendario BOE del año siguiente.")
            continue
        break
    estimate = {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
                "is_active": config.is_active}
    if include_adjustments:
        estimate["adjustments"] = adjustments
    return estimate, delivery_date


def estimate_with_calendar(session, config, cart_items=None, today=None, include_adjustments=False):
    current_day = today or madrid_today()
    adjustments = calculate_delivery_adjustment_days(cart_items or [], config)
    start = current_day + timedelta(days=config.delivery_days + adjustments)
    end = start + timedelta(days=config.range_days)
    years = set(range(start.year, end.year + 1))
    holidays = confirmed_holidays(session, min(years), max(years))
    try:
        return build_delivery_estimate(config, cart_items, current_day, include_adjustments,
                                       holidays=holidays, calendar_years=years)
    except NextCalendarUnavailable:
        next_year = end.year + 1
        holidays.update(confirmed_holidays(session, next_year, next_year))
        years.add(next_year)
        return build_delivery_estimate(config, cart_items, current_day, include_adjustments,
                                       holidays=holidays, calendar_years=years)
