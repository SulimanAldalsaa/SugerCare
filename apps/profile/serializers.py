from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone
from rest_framework import serializers

from .models import DiabetesType, PatientHealthProfile, PatientSex


def patient_local_today(user):
    """Resolve the current calendar date in the patient's stored IANA time zone."""
    tz_name = getattr(user, "time_zone", "") or ""
    if tz_name:
        try:
            return timezone.now().astimezone(ZoneInfo(tz_name)).date()
        except (ValueError, ZoneInfoNotFoundError):
            pass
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


class ProfileDateField(serializers.DateField):
    """Date field accepting YYYY-MM-DD and treating blank string as null when nullable."""

    def validate_empty_values(self, data):
        if self.allow_null and isinstance(data, str) and not data.strip():
            return (True, None)
        return super().validate_empty_values(data)

    def to_internal_value(self, data):
        if isinstance(data, (bool, datetime)) or not isinstance(data, (str, date)):
            self.fail("invalid")
        return super().to_internal_value(data)


class NullableBlankChoiceField(serializers.ChoiceField):
    """Choice field treating null or blank string as empty string."""

    def validate_empty_values(self, data):
        if data is None or data == "":
            return (True, "")
        return super().validate_empty_values(data)

    def to_internal_value(self, data):
        if isinstance(data, bool) or not isinstance(data, str):
            self.fail("invalid_choice", input=data)
        return super().to_internal_value(data)


class NullableBlankCharField(serializers.CharField):
    """String field that treats null as empty string while rejecting non-string types."""

    def validate_empty_values(self, data):
        if data is None and self.allow_blank:
            return (True, "")
        return super().validate_empty_values(data)

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class ProfileDetailSerializer(serializers.ModelSerializer):
    """Read representation for a patient's health profile."""

    message = serializers.CharField(read_only=True)

    class Meta:
        model = PatientHealthProfile
        fields = (
            "message",
            "diabetes_type",
            "diagnosis_date",
            "date_of_birth",
            "sex",
            "height_cm",
            "weight_kg",
            "health_notes",
        )
        read_only_fields = fields

    def __init__(self, instance=None, *, message="", **kwargs):
        self._message = message
        super().__init__(instance=instance, **kwargs)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        return {"message": self._message, **data}


class ProfileWriteSerializer(serializers.ModelSerializer):
    """Strict create/update serializer enforcing SRS profile fields and bounds."""

    default_error_messages = {"invalid": "بيانات الطلب غير صالحة."}

    diabetes_type = serializers.ChoiceField(
        choices=DiabetesType.choices,
        error_messages={
            "required": "نوع السكري مطلوب.",
            "blank": "نوع السكري مطلوب.",
            "null": "اختر نوع سكري صالحاً.",
            "invalid_choice": "اختر نوع سكري صالحاً.",
        },
    )
    diagnosis_date = ProfileDateField(
        error_messages={
            "required": "تاريخ التشخيص مطلوب.",
            "null": "تاريخ التشخيص مطلوب.",
            "invalid": "أدخل تاريخ التشخيص بصيغة YYYY-MM-DD.",
        },
    )
    date_of_birth = ProfileDateField(
        required=False,
        allow_null=True,
        error_messages={
            "invalid": "أدخل تاريخ الميلاد بصيغة YYYY-MM-DD.",
        },
    )
    sex = NullableBlankChoiceField(
        choices=PatientSex.choices,
        required=False,
        allow_blank=True,
        allow_null=True,
        error_messages={
            "invalid_choice": "اختر الجنس بشكل صالح.",
        },
    )
    height_cm = StrictDecimalField(
        label_ar="الطول",
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0.01"),
        max_value=Decimal("999.99"),
        required=False,
        allow_null=True,
    )
    weight_kg = StrictDecimalField(
        label_ar="الوزن",
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0.01"),
        max_value=Decimal("999.99"),
        required=False,
        allow_null=True,
    )
    health_notes = NullableBlankCharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=5000,
        error_messages={
            "invalid": "أدخل الملاحظات الصحية كنص صالح.",
            "max_length": "الملاحظات الصحية أطول من الحد المسموح.",
        },
    )

    class Meta:
        model = PatientHealthProfile
        fields = (
            "diabetes_type",
            "diagnosis_date",
            "date_of_birth",
            "sex",
            "height_cm",
            "weight_kg",
            "health_notes",
        )

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            return super().to_internal_value(data)
        for key in data:
            if key not in self.fields:
                raise serializers.ValidationError({key: "هذا الحقل غير مدعوم في الملف الصحي."})
        return super().to_internal_value(data)

    def validate_diabetes_type(self, value):
        if isinstance(value, bool) or value not in DiabetesType.values:
            raise serializers.ValidationError("اختر نوع سكري صالحاً.")
        return value

    def validate_sex(self, value):
        if value is None:
            return ""
        if isinstance(value, bool) or value not in ("", *PatientSex.values):
            raise serializers.ValidationError("اختر الجنس بشكل صالح.")
        return value

    def _today(self):
        request = self.context.get("request")
        return patient_local_today(getattr(request, "user", None))

    def validate_diagnosis_date(self, value):
        if value > self._today():
            raise serializers.ValidationError("لا يمكن أن يكون تاريخ التشخيص في المستقبل.")
        return value

    def validate_date_of_birth(self, value):
        if value is not None and value > self._today():
            raise serializers.ValidationError("لا يمكن أن يكون تاريخ الميلاد في المستقبل.")
        return value
