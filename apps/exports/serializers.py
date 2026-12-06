from rest_framework import serializers

from apps.glucose.models import GlucoseUnit
from apps.glucose.services import add_calendar_months


class ExportCreateSerializer(serializers.Serializer):
    """Input validation for FR-115–FR-117 CSV export requests (local dates up to 12 months)."""

    default_error_messages = {"invalid": "بيانات الطلب غير صالحة."}
    IGNORED_OWNER_KEYS = ("account", "account_id", "user", "user_id")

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

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            return super().to_internal_value(data)
        sanitized = {key: value for key, value in data.items() if key not in self.IGNORED_OWNER_KEYS}
        return super().to_internal_value(sanitized)

    def validate(self, attrs):
        start_date = attrs["start_date"]
        end_date = attrs["end_date"]
        if end_date < start_date:
            raise serializers.ValidationError(
                {"end_date": "تاريخ النهاية يجب أن يكون مساوياً لتاريخ البداية أو بعده."}
            )
        if end_date > add_calendar_months(start_date, 12):
            raise serializers.ValidationError(
                {"end_date": "الحد الأقصى لفترة التصدير هو اثنا عشر شهراً."}
            )
        return attrs


class ExportCreateResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    exported = serializers.BooleanField()
    empty_state = serializers.CharField(allow_null=True)
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    preferred_unit = serializers.ChoiceField(choices=GlucoseUnit.choices, allow_null=True)
    record_count = serializers.IntegerField()
    export_id = serializers.UUIDField(allow_null=True)
    download_url = serializers.CharField(allow_null=True)
    file_name = serializers.CharField(allow_null=True)
    expires_at = serializers.DateTimeField(allow_null=True)
