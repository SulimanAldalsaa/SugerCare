import calendar
import re
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal, ROUND_HALF_UP

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from apps.common import patient_zone

from .models import GlucosePreference, GlucoseUnit

CONVERSION_FACTOR = Decimal("18.0182")


def preferred_unit_for(user) -> str | None:
    """Return the patient's chosen display unit or None when still unset."""
    pref = GlucosePreference.objects.filter(account=user).only("preferred_unit").first()
    return pref.preferred_unit if pref else None


def convert_glucose_raw(value: Decimal, from_unit: str, to_unit: str) -> Decimal:
    """Convert a glucose measurement between mg/dL and mmol/L without intermediate rounding."""
    if from_unit == to_unit:
        return value
    if from_unit == GlucoseUnit.MMOL_L and to_unit == GlucoseUnit.MG_DL:
        return value * CONVERSION_FACTOR
    if from_unit == GlucoseUnit.MG_DL and to_unit == GlucoseUnit.MMOL_L:
        return value / CONVERSION_FACTOR
    raise ValueError("Unsupported glucose unit")


def round_glucose_for_display(value: Decimal, unit: str) -> Decimal:
    """Round final display/export glucose values Half Up: 0 decimals for mg/dL, 1 for mmol/L."""
    quantum = Decimal("1") if unit == GlucoseUnit.MG_DL else Decimal("0.1")
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def format_glucose_value(value: Decimal, from_unit: str, to_unit: str) -> str:
    """Convert and round a stored reading for display in the target unit."""
    converted = convert_glucose_raw(value, from_unit, to_unit)
    return f"{round_glucose_for_display(converted, to_unit):f}"


def compute_glucose_mean(measurements, target_unit: str | None) -> str | None:
    """Compute mixed-unit arithmetic mean without intermediate rounding, rounded Half Up once."""
    if not measurements or not target_unit:
        return None
    raw_values = [convert_glucose_raw(item.value, item.entered_unit, target_unit) for item in measurements]
    raw_mean = sum(raw_values) / Decimal(len(raw_values))
    return f"{round_glucose_for_display(raw_mean, target_unit):f}"


def add_calendar_months(start: date, months: int) -> date:
    """Add calendar months clamping end-of-month days to the target month's length."""
    month_index = (start.month - 1) + months
    year = start.year + month_index // 12
    month = (month_index % 12) + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def local_date_range_to_utc(start_date: date, end_date: date, user) -> tuple[datetime, datetime]:
    """Convert inclusive patient-local dates [start_date, end_date] to half-open UTC [start, end)."""
    tz = patient_zone(user) or dt_timezone.utc
    next_day = end_date + timedelta(days=1)
    local_start = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0)
    local_end = datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0)
    return (
        local_start.replace(tzinfo=tz, fold=0).astimezone(dt_timezone.utc),
        local_end.replace(tzinfo=tz, fold=0).astimezone(dt_timezone.utc),
    )


def parse_utc_offset(offset_value):
    """Parse an explicit ISO UTC offset string like '+02:00', '-04:00', or 'Z'."""
    if offset_value in (None, ""):
        return None
    if isinstance(offset_value, bool) or not isinstance(offset_value, str):
        raise ValidationError({"utc_offset": "صيغة إزاحة التوقيت غير صالحة."})
    text = offset_value.strip()
    if text.upper() == "Z":
        return timedelta(0)
    match = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", text)
    if not match:
        raise ValidationError({"utc_offset": "صيغة إزاحة التوقيت غير صالحة."})
    sign = 1 if match.group(1) == "+" else -1
    hours, minutes = int(match.group(2)), int(match.group(3))
    if hours > 14 or minutes >= 60 or (hours == 14 and minutes > 0):
        raise ValidationError({"utc_offset": "قيمة إزاحة التوقيت غير صالحة."})
    return sign * timedelta(hours=hours, minutes=minutes)


def _is_skipped_wall_time(naive_dt: datetime, tz) -> bool:
    aware = naive_dt.replace(tzinfo=tz, fold=0)
    return aware.astimezone(dt_timezone.utc).astimezone(tz).replace(tzinfo=None) != naive_dt


def resolve_measurement_time(raw_dt, *, user, utc_offset=None, fold=None) -> datetime:
    """Resolve local/aware measurement timestamp to UTC, handling DST gaps, folds, and future checks."""
    if isinstance(raw_dt, bool) or not isinstance(raw_dt, str) or not raw_dt.strip():
        raise ValidationError({"event_time": "أدخل تاريخ ووقت القياس بصيغة صالحة."})

    text = raw_dt.strip()
    if not re.search(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", text):
        raise ValidationError({"event_time": "أدخل تاريخ ووقت القياس بصيغة ISO متضمنةً الساعة والدقيقة."})

    parsed = parse_datetime(text)
    if parsed is None:
        raise ValidationError({"event_time": "أدخل تاريخ ووقت القياس بصيغة ISO صالحة."})

    parsed_offset = parse_utc_offset(utc_offset)
    if fold is not None:
        if isinstance(fold, bool) or fold not in (0, 1):
            raise ValidationError({"fold": "قيمة fold يجب أن تكون 0 أو 1."})

    tz = patient_zone(user)

    if timezone.is_naive(parsed):
        if tz is None:
            offset = parsed_offset if parsed_offset is not None else timedelta(0)
            utc_dt = parsed.replace(tzinfo=dt_timezone(offset)).astimezone(dt_timezone.utc)
        else:
            if _is_skipped_wall_time(parsed, tz):
                raise ValidationError({"event_time": "الوقت المدخل غير موجود بسبب انتقال التوقيت الصيفي/الشتوي."})
            dt0 = parsed.replace(tzinfo=tz, fold=0)
            dt1 = parsed.replace(tzinfo=tz, fold=1)
            if dt0.utcoffset() != dt1.utcoffset():
                if parsed_offset is not None:
                    if parsed_offset == dt0.utcoffset():
                        aware = dt0
                    elif parsed_offset == dt1.utcoffset():
                        aware = dt1
                    else:
                        raise ValidationError({"utc_offset": "إزاحة التوقيت لا تطابق هذا الوقت في منطقتك الزمنية."})
                elif fold is not None:
                    aware = dt0 if fold == 0 else dt1
                else:
                    raise ValidationError({"event_time": "الوقت المدخل مكرر بسبب تغيير التوقيت؛ يرجى تحديد إزاحة التوقيت."})
            else:
                if parsed_offset is not None and parsed_offset != dt0.utcoffset():
                    raise ValidationError({"utc_offset": "إزاحة التوقيت لا تطابق منطقتك الزمنية في هذا الوقت."})
                aware = dt0
            utc_dt = aware.astimezone(dt_timezone.utc)
    else:
        if parsed_offset is not None and parsed.utcoffset() != parsed_offset:
            raise ValidationError({"utc_offset": "إزاحة التوقيت لا تطابق الطابع الزمني المرسل."})
        if tz is not None and parsed.utcoffset() != timedelta(0):
            wall = parsed.replace(tzinfo=None)
            dt0 = wall.replace(tzinfo=tz, fold=0)
            dt1 = wall.replace(tzinfo=tz, fold=1)
            if parsed.utcoffset() in (dt0.utcoffset(), dt1.utcoffset()) and _is_skipped_wall_time(wall, tz):
                raise ValidationError({"event_time": "الوقت المدخل غير موجود بسبب انتقال التوقيت الصيفي/الشتوي."})
        utc_dt = parsed.astimezone(dt_timezone.utc)

    if utc_dt > timezone.now():
        raise ValidationError({"event_time": "لا يمكن تسجيل وقت قياس في المستقبل."})

    return utc_dt


def format_local_time(utc_dt: datetime, user) -> tuple[str, str]:
    """Convert stored UTC instant to the patient's local ISO-8601 timestamp and zone name."""
    tz = patient_zone(user)
    if tz is None:
        return utc_dt.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z"), "UTC"
    return utc_dt.astimezone(tz).isoformat(), tz.key
