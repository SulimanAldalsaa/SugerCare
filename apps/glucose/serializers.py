from decimal import Decimal

from rest_framework import serializers

from apps.common import StrictDecimalField

from .models import BloodGlucoseMeasurement, GlucosePreference, GlucoseUnit, MeasurementContext
from .services import format_glucose_value, format_local_time, resolve_measurement_time


class GlucosePreferenceSerializer(serializers.Serializer):
    default_error_messages = {"invalid": "بيانات الطلب غير صالحة."}
    message = serializers.CharField(read_only=True)
    preferred_unit = serializers.ChoiceField(
        choices=GlucoseUnit.choices,
        error_messages={
            "required": "اختر وحدة قياس السكر (mg/dL أو mmol/L).",
            "blank": "اختر وحدة قياس السكر (mg/dL أو mmol/L).",
            "null": "اختر وحدة قياس السكر (mg/dL أو mmol/L).",
            "invalid_choice": "وحدة قياس السكر غير مدعومة؛ اختر mg/dL أو mmol/L.",
        },
    )

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            return super().to_internal_value(data)
        return super().to_internal_value(data)

    def validate_preferred_unit(self, value):
        if isinstance(value, bool) or value not in GlucoseUnit.values:
            raise serializers.ValidationError("وحدة قياس السكر غير مدعومة؛ اختر mg/dL أو mmol/L.")
        return value


class GlucoseMeasurementDetailSerializer(serializers.ModelSerializer):
    """Read representation preserving entered values while presenting display unit and local time."""

    value = serializers.SerializerMethodField()
    display_value = serializers.SerializerMethodField()
    display_unit = serializers.SerializerMethodField()
    context_label = serializers.SerializerMethodField()
    event_time_utc = serializers.SerializerMethodField()
    event_time_local = serializers.SerializerMethodField()
    time_zone = serializers.SerializerMethodField()

    class Meta:
        model = BloodGlucoseMeasurement
        fields = (
            "id",
            "value",
            "entered_unit",
            "display_value",
            "display_unit",
            "context",
            "context_label",
            "event_time_utc",
            "event_time_local",
            "time_zone",
        )
        read_only_fields = fields

    def _preferred_unit(self):
        return self.context.get("preferred_unit")

    def _user(self, obj):
        request = self.context.get("request")
        return getattr(request, "user", None) or obj.account

    def get_value(self, obj) -> str:
        return f"{obj.value:f}"

    def get_display_unit(self, obj) -> str | None:
        return self._preferred_unit()

    def get_display_value(self, obj) -> str | None:
        unit = self._preferred_unit()
        if not unit:
            return None
        return format_glucose_value(obj.value, obj.entered_unit, unit)

    def get_context_label(self, obj) -> str:
        return obj.get_context_display()

    def get_event_time_utc(self, obj) -> str:
        return obj.event_time_utc.isoformat().replace("+00:00", "Z")

    def get_event_time_local(self, obj) -> str:
        local_iso, _ = format_local_time(obj.event_time_utc, self._user(obj))
        return local_iso

    def get_time_zone(self, obj) -> str:
        _, tz_name = format_local_time(obj.event_time_utc, self._user(obj))
        return tz_name


class GlucoseMeasurementResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    measurement = GlucoseMeasurementDetailSerializer()


class GlucosePreferenceReadSerializer(serializers.Serializer):
    message = serializers.CharField()
    preferred_unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)


class GlucoseMessageSerializer(serializers.Serializer):
    message = serializers.CharField()


class GlucosePaginatedListSerializer(serializers.Serializer):
    message = serializers.CharField()
    preferred_unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = GlucoseMeasurementDetailSerializer(many=True)


class GlucoseMeasurementWriteSerializer(serializers.Serializer):
    """Create/update serializer for glucose readings with strict validation and DST resolution."""

    default_error_messages = {"invalid": "بيانات الطلب غير صالحة."}
    IGNORED_OWNER_KEYS = ("account", "account_id", "user", "user_id")

    value = StrictDecimalField(
        label_ar="قيمة القياس",
        max_digits=6,
        decimal_places=2,
        min_value=Decimal("0.01"),
        max_value=Decimal("9999.99"),
    )
    entered_unit = serializers.ChoiceField(
        choices=GlucoseUnit.choices,
        error_messages={
            "required": "وحدة القياس مطلوبة.",
            "blank": "وحدة القياس مطلوبة.",
            "null": "اختر وحدة قياس صالحة.",
            "invalid_choice": "وحدة القياس غير مدعومة؛ اختر mg/dL أو mmol/L.",
        },
    )
    context = serializers.ChoiceField(
        choices=MeasurementContext.choices,
        error_messages={
            "required": "سياق القياس مطلوب.",
            "blank": "سياق القياس مطلوب.",
            "null": "اختر سياق قياس صالحاً.",
            "invalid_choice": "سياق القياس غير مدعوم.",
        },
    )
    event_time = serializers.CharField(
        write_only=True,
        error_messages={
            "required": "تاريخ ووقت القياس مطلوب.",
            "blank": "تاريخ ووقت القياس مطلوب.",
            "null": "تاريخ ووقت القياس مطلوب.",
            "invalid": "أدخل تاريخ ووقت القياس بصيغة صالحة.",
        },
    )
    utc_offset = serializers.CharField(required=False, allow_blank=True, allow_null=True, write_only=True)
    fold = serializers.IntegerField(required=False, allow_null=True, write_only=True)
    confirm_duplicate = serializers.BooleanField(
        required=False,
        default=False,
        write_only=True,
        error_messages={"invalid": "قيمة تأكيد التكرار غير صالحة."},
    )

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            return super().to_internal_value(data)
        if isinstance(data.get("fold"), bool):
            raise serializers.ValidationError({"fold": "قيمة fold يجب أن تكون 0 أو 1."})
        sanitized = {k: v for k, v in data.items() if k not in self.IGNORED_OWNER_KEYS}
        return super().to_internal_value(sanitized)

    def validate_entered_unit(self, value):
        if isinstance(value, bool) or value not in GlucoseUnit.values:
            raise serializers.ValidationError("وحدة القياس غير مدعومة؛ اختر mg/dL أو mmol/L.")
        return value

    def validate_context(self, value):
        if isinstance(value, bool) or value not in MeasurementContext.values:
            raise serializers.ValidationError("سياق القياس غير مدعوم.")
        return value

    def validate(self, attrs):
        request = self.context["request"]
        if "event_time" in attrs or self.instance is None:
            attrs["event_time_utc"] = resolve_measurement_time(
                attrs.get("event_time"),
                user=request.user,
                utc_offset=attrs.pop("utc_offset", None),
                fold=attrs.pop("fold", None),
            )
            attrs.pop("event_time", None)
        elif "utc_offset" in attrs or "fold" in attrs:
            raise serializers.ValidationError({"event_time": "أرسل وقت القياس مع إزاحة التوقيت."})
        return attrs

    def create(self, validated_data):
        validated_data.pop("confirm_duplicate", None)
        return BloodGlucoseMeasurement.objects.create(**validated_data)

    def update(self, instance, validated_data):
        validated_data.pop("confirm_duplicate", None)
        for field, val in validated_data.items():
            setattr(instance, field, val)
        instance.save(update_fields=list(validated_data.keys()))
        return instance
