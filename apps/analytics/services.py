from collections import defaultdict
from datetime import date

from apps.common import patient_zone
from apps.glucose.models import BloodGlucoseMeasurement, MeasurementContext
from apps.glucose.serializers import GlucoseMeasurementDetailSerializer
from apps.glucose.services import compute_glucose_mean, local_date_range_to_utc, preferred_unit_for

EMPTY_ANALYTICS_MESSAGE = "لا توجد قراءات سكر مسجلة خلال الفترة المحددة."
EMPTY_CONTEXT_MESSAGE = "لا توجد بيانات"


def build_analytics_payload(user, *, start_date: date, end_date: date, request=None) -> dict:
    """Compute descriptive chart series, period mean, and context means in patient local time."""
    tz = patient_zone(user)
    tz_name = tz.key if tz is not None else "UTC"
    preferred_unit = preferred_unit_for(user)
    utc_start, utc_end = local_date_range_to_utc(start_date, end_date, user)

    readings = list(
        BloodGlucoseMeasurement.objects.filter(
            account=user,
            event_time_utc__gte=utc_start,
            event_time_utc__lt=utc_end,
        ).order_by("event_time_utc", "id")
    )

    if not readings:
        return {
            "message": "التحليلات الوصفية",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "time_zone": tz_name,
            "preferred_unit": preferred_unit,
            "empty_state": EMPTY_ANALYTICS_MESSAGE,
            "total_readings": 0,
            "period_average": None,
            "context_comparisons": None,
            "chart": None,
        }

    ctx = {"request": request, "preferred_unit": preferred_unit}
    points = GlucoseMeasurementDetailSerializer(readings, many=True, context=ctx).data
    period_mean = compute_glucose_mean(readings, preferred_unit)

    grouped = defaultdict(list)
    for item in readings:
        if item.context in MeasurementContext.values:
            grouped[item.context].append(item)

    context_comparisons = []
    for ctx_value, ctx_label in MeasurementContext.choices:
        group = grouped.get(ctx_value, [])
        if not group:
            context_comparisons.append(
                {
                    "context": ctx_value,
                    "context_label": ctx_label,
                    "count": 0,
                    "unit": preferred_unit,
                    "mean_value": None,
                    "has_data": False,
                    "empty_message": EMPTY_CONTEXT_MESSAGE,
                }
            )
        else:
            context_comparisons.append(
                {
                    "context": ctx_value,
                    "context_label": ctx_label,
                    "count": len(group),
                    "unit": preferred_unit,
                    "mean_value": compute_glucose_mean(group, preferred_unit),
                    "has_data": True,
                    "empty_message": None,
                }
            )

    y_axis_label = f"مستوى السكر ({preferred_unit})" if preferred_unit else "مستوى السكر"
    if preferred_unit and period_mean is not None:
        text_summary = (
            f"تتضمن الفترة من {start_date.isoformat()} إلى {end_date.isoformat()} "
            f"عدد {len(readings)} قراءة بالوحدة {preferred_unit} بمتوسط {period_mean} {preferred_unit}."
        )
    else:
        text_summary = (
            f"تتضمن الفترة من {start_date.isoformat()} إلى {end_date.isoformat()} "
            f"عدد {len(readings)} قراءة."
        )

    return {
        "message": "التحليلات الوصفية",
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "time_zone": tz_name,
        "preferred_unit": preferred_unit,
        "empty_state": None,
        "total_readings": len(readings),
        "period_average": {
            "count": len(readings),
            "unit": preferred_unit,
            "mean_value": period_mean,
        },
        "context_comparisons": context_comparisons,
        "chart": {
            "x_axis_label": "التاريخ والوقت المحلي",
            "y_axis_label": y_axis_label,
            "unit": preferred_unit,
            "text_summary": text_summary,
            "points": points,
        },
    }
