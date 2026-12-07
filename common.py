from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone
from rest_framework import serializers


def patient_zone(user):
    """Return the patient's validated ZoneInfo or None when unset/invalid."""
    tz_name = getattr(user, "time_zone", "") or ""
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except (ValueError, ZoneInfoNotFoundError):
            pass
    return None


def patient_local_today(user):
    """Resolve the current calendar date in the patient's stored IANA time zone."""
    tz = patient_zone(user)
    if tz is not None:
        return timezone.now().astimezone(tz).date()
    return timezone.localdate()


class StrictDecimalField(serializers.DecimalField):
    """Decimal input enforcing exact scale and bounds without silent rounding."""

    def __init__(self, *, label_ar="القيمة", **kwargs):
        min_value = kwargs.get("min_value", Decimal("0.01"))
        max_value = kwargs.get("max_value", Decimal("999.99"))
        decimal_places = kwargs.get("decimal_places", 2)
        kwargs.setdefault(
            "error_messages",
            {
                "required": f"{label_ar} مطلوب.",
                "null": f"{label_ar} غير صالح.",
                "invalid": f"أدخل {label_ar} كقيمة رقمية صالحة.",
                "min_value": f"يجب أن يكون {label_ar} بين {min_value} و{max_value}.",
                "max_value": f"يجب أن يكون {label_ar} بين {min_value} و{max_value}.",
                "max_digits": f"يجب أن يكون {label_ar} بين {min_value} و{max_value} بحد أقصى خانتين عشريتين.",
                "max_whole_digits": f"يجب أن يكون {label_ar} بين {min_value} و{max_value}.",
                "max_decimal_places": f"يُسمح بحد أقصى {decimal_places} خانات عشرية في {label_ar}.",
                "max_string_length": f"قيمة {label_ar} غير صالحة.",
            },
        )
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        if isinstance(data, bool) or not isinstance(data, (int, float, str, Decimal)):
            self.fail("invalid")
        value = super().to_internal_value(data)
        if not value.is_finite():
            self.fail("invalid")
        return value
