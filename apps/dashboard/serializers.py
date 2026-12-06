from rest_framework import serializers

from apps.glucose.models import GlucoseUnit
from apps.glucose.serializers import GlucoseMeasurementDetailSerializer


class DashboardSummarySerializer(serializers.Serializer):
    count = serializers.IntegerField()
    unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)
    latest_reading = GlucoseMeasurementDetailSerializer()
    mean_value = serializers.CharField(allow_null=True)
    trend = GlucoseMeasurementDetailSerializer(many=True, allow_null=True)


class DashboardResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    preferred_unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)
    empty_state = serializers.CharField(allow_null=True)
    recent_readings = GlucoseMeasurementDetailSerializer(many=True)
    summary = DashboardSummarySerializer(allow_null=True)
