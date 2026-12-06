from apps.glucose.models import BloodGlucoseMeasurement
from apps.glucose.serializers import GlucoseMeasurementDetailSerializer
from apps.glucose.services import compute_glucose_mean, preferred_unit_for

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

    mean_value = compute_glucose_mean(recent, preferred_unit)
    trend = list(reversed(serialized_recent)) if preferred_unit and len(recent) >= 2 else None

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
