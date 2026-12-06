from rest_framework import serializers

from apps.glucose.models import GlucoseUnit, MeasurementContext
from apps.glucose.serializers import GlucoseMeasurementDetailSerializer
from apps.glucose.services import add_calendar_months


class AnalyticsQuerySerializer(serializers.Serializer):
    start_date = serializers.DateField(
        error_messages={
            "required": "تاريخ البداية مطلوب.",
            "null": "تاريخ البداية مطلوب.",
            "invalid": "أدخل تاريخ البداية بصيغة YYYY-MM-DD.",
        }
    )
    end_date = serializers.DateField(
        error_messages={
            "required": "تاريخ النهاية مطلوب.",
            "null": "تاريخ النهاية مطلوب.",
            "invalid": "أدخل تاريخ النهاية بصيغة YYYY-MM-DD.",
        }
    )

    def validate(self, attrs):
        start_date = attrs["start_date"]
        end_date = attrs["end_date"]
        if end_date < start_date:
            raise serializers.ValidationError({"end_date": "تاريخ النهاية يجب أن يكون مساوياً لتاريخ البداية أو بعده."})
        if end_date > add_calendar_months(start_date, 6):
            raise serializers.ValidationError({"end_date": "الحد الأقصى لفترة التحليل هو ستة أشهر."})
        return attrs


class AnalyticsPeriodAverageSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)
    mean_value = serializers.CharField(allow_null=True)


class AnalyticsContextComparisonSerializer(serializers.Serializer):
    context = serializers.ChoiceField(choices=MeasurementContext.choices)
    context_label = serializers.CharField()
    count = serializers.IntegerField()
    unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)
    mean_value = serializers.CharField(allow_null=True)
    has_data = serializers.BooleanField()
    empty_message = serializers.CharField(allow_null=True)


class AnalyticsChartSerializer(serializers.Serializer):
    x_axis_label = serializers.CharField()
    y_axis_label = serializers.CharField()
    unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)
    text_summary = serializers.CharField(allow_null=True)
    points = GlucoseMeasurementDetailSerializer(many=True)


class AnalyticsResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    time_zone = serializers.CharField()
    preferred_unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)
    empty_state = serializers.CharField(allow_null=True)
    total_readings = serializers.IntegerField()
    period_average = AnalyticsPeriodAverageSerializer(allow_null=True)
    context_comparisons = AnalyticsContextComparisonSerializer(many=True, allow_null=True)
    chart = AnalyticsChartSerializer(allow_null=True)
