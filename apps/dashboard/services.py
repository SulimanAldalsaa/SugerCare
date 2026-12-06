from decimal import Decimal

from apps.glucose.models import BloodGlucoseMeasurement
from apps.glucose.serializers import GlucoseMeasurementDetailSerializer
from apps.glucose.services import convert_glucose_raw, preferred_unit_for, round_glucose_for_display

EMPTY_DASHBOARD_MESSAGE = "لا توجد قراءات سكر مسجلة بعد."


def build_dashboard_payload(user, request=None) -> dict:
    """Build owner-scoped dashboard readings, mean, and chronological trend under BRL-103."""
    preferred_unit = preferred_unit_for(user)
    recent = list(
        BloodGlucoseMeasurement.objects.filter(account=user).order_by("-event_time_utc", "-id")[:5]
    )
    if not recent:
        return {
            "message": "لوحة المتابعة",
            "preferred_unit": preferred_unit,
            "empty_state": EMPTY_DASHBOARD_MESSAGE,
            "recent_readings": [],
            "summary": None,
        }

    ctx = {"request": request, "preferred_unit": preferred_unit}
    serialized_recent = GlucoseMeasurementDetailSerializer(recent, many=True, context=ctx).data

    mean_value = None
    trend = None
    if preferred_unit:
        raw_values = [convert_glucose_raw(item.value, item.entered_unit, preferred_unit) for item in recent]
        raw_mean = sum(raw_values) / Decimal(len(raw_values))
        mean_value = f"{round_glucose_for_display(raw_mean, preferred_unit):f}"
        if len(recent) >= 2:
            trend = list(reversed(serialized_recent))

    return {
        "message": "لوحة المتابعة",
        "preferred_unit": preferred_unit,
        "empty_state": None,
        "recent_readings": serialized_recent,
        "summary": {
            "count": len(recent),
            "unit": preferred_unit,
            "latest_reading": serialized_recent[0],
            "mean_value": mean_value,
            "trend": trend,
        },
    }
