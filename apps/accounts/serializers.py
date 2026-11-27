from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rest_framework import serializers

from .models import User


def detected_time_zone(name):
    if not isinstance(name, str) or not 0 < len(name) <= 64:
        return ""
    try:
        ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return ""
    return name


class AccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ("email", "time_zone")
        read_only_fields = fields


class RegistrationSerializer(serializers.Serializer):
    time_zone = serializers.CharField(required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=1024)
    email_error = "أدخل بريداً إلكترونياً صالحاً."
    email = serializers.EmailField(
        max_length=254,
        error_messages=dict.fromkeys(("required", "blank", "invalid", "max_length"), email_error),
    )

    def validate_email(self, value):
        return value.lower()


class EmailSerializer(serializers.Serializer):
    email = serializers.EmailField()


class LoginSerializer(EmailSerializer):
    password = serializers.CharField(write_only=True)
    time_zone = serializers.CharField(required=False)


class ResetCodeSerializer(EmailSerializer):
    otp = serializers.RegexField(r"^[0-9]{6}$")


class VerifyEmailSerializer(ResetCodeSerializer):
    password = serializers.CharField(required=False, write_only=True)


class ResetPasswordSerializer(EmailSerializer):
    reset_token = serializers.CharField()
    new_password = serializers.CharField(write_only=True)


class PreferencesSerializer(serializers.Serializer):
    time_zone = serializers.CharField(required=False)

    def validate_time_zone(self, name):
        if not detected_time_zone(name):
            raise serializers.ValidationError("المنطقة الزمنية غير صالحة.")
        return name


class ChangeEmailSerializer(serializers.Serializer):
    new_email = serializers.EmailField()


class ConfirmEmailSerializer(ChangeEmailSerializer):
    otp = serializers.RegexField(r"^[0-9]{6}$")


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)


class RequestDeletionSerializer(serializers.Serializer):
    confirm = serializers.ChoiceField(choices=[True])


class MessageSerializer(serializers.Serializer):
    message = serializers.CharField()


class AccessTokenSerializer(MessageSerializer):
    access_token = serializers.CharField()


class ResetTokenSerializer(MessageSerializer):
    reset_token = serializers.CharField()
