"""Centralized, presentation-only formatting for KAANIX Cloud."""
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo


def display_quantity(value):
    """Render a physical quantity with at most two decimals, truncated toward zero."""
    try:
        number = Decimal(str(value if value is not None else 0))
    except (InvalidOperation, TypeError, ValueError):
        return "0"
    if not number.is_finite():
        return "0"
    truncated = number.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    rendered = format(truncated, "f").rstrip("0").rstrip(".")
    return "0" if rendered in {"", "-0"} else rendered

def _local(value, timezone_name="UTC"):
    if value in (None, ""): return None
    if isinstance(value, str):
        try: value=datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try: value=date.fromisoformat(value)
            except ValueError: return None
    if isinstance(value, date) and not isinstance(value, datetime): return value
    if value.tzinfo is None: value=value.replace(tzinfo=timezone.utc)
    try: zone=ZoneInfo(timezone_name or "UTC")
    except Exception: zone=timezone.utc
    return value.astimezone(zone)

def display_date(value, timezone_name="UTC"):
    value=_local(value, timezone_name)
    return value.strftime("%d/%m/%Y") if value else "—"

def display_datetime(value, timezone_name="UTC"):
    value=_local(value, timezone_name)
    return value.strftime("%d/%m/%Y %H:%M") if value else "—"
