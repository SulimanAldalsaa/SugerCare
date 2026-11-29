import logging
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenBlacklistSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from .models import User
from .views import INVALID, lookup_patient

logger = logging.getLogger(__name__)
DENIED = "تعذّر تسجيل الدخول بهذه البيانات."


def detected_time_zone(name):
    if not isinstance(name, str) or not 0 < len(name) <= 64:
        return ""
    try:
        ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return ""
    return name


@sensitive_variables("password")
def validate_strong_password(password, user=None, field="new_password"):
    try:
        validate_password(password, user=user)
    except DjangoValidationError as exc:
        message = exc.messages[0] if exc.messages else "كلمة المرور لا تستوفي الشروط."
        raise serializers.ValidationError({field: message}) from exc


class AccountInputSerializer(serializers.Serializer):
    default_error_messages = {"invalid": "بيانات الطلب غير صالحة."}


class NormalizedEmailField(serializers.EmailField):
    def __init__(self, **kwargs):
        kwargs.setdefault("max_length", 254)
        kwargs.setdefault(
            "error_messages",
            dict.fromkeys(("required", "blank", "invalid", "max_length"), "أدخل بريداً إلكترونياً صالحاً."),
        )
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        return super().to_internal_value(data).lower()


class OTPField(serializers.RegexField):
    def __init__(self, **kwargs):
        kwargs.setdefault("error_messages", dict.fromkeys(("required", "blank", "invalid"), INVALID))
        super().__init__(r"^[0-9]{6}$", **kwargs)


class StrongPasswordField(serializers.CharField):
    def __init__(self, **kwargs):
        kwargs.setdefault("write_only", True)
        kwargs.setdefault("trim_whitespace", False)
        kwargs.setdefault("max_length", 1024)
        kwargs.setdefault(
            "error_messages",
            dict.fromkeys(("required", "blank", "invalid", "max_length"), "كلمة المرور لا تستوفي الشروط."),
        )
        super().__init__(**kwargs)


class AccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ("email", "time_zone")
        read_only_fields = fields


class MessageSerializer(serializers.Serializer):
    message = serializers.CharField()


class AccountDetailSerializer(MessageSerializer):
    email = serializers.EmailField(read_only=True)
    time_zone = serializers.CharField(read_only=True)


class TokenPairSerializer(MessageSerializer):
    access = serializers.CharField(read_only=True)
    refresh = serializers.CharField(read_only=True)


class TokenRefreshResponseSerializer(serializers.Serializer):
    access = serializers.CharField(read_only=True)
    refresh = serializers.CharField(read_only=True)


class RegistrationSerializer(AccountInputSerializer):
    time_zone = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    password = StrongPasswordField()
    email = NormalizedEmailField()

    def validate(self, attrs):
        validate_strong_password(attrs["password"], user=User(email=attrs["email"]), field="password")
        return attrs


class EmailSerializer(AccountInputSerializer):
    email = NormalizedEmailField()


class VerifyEmailSerializer(EmailSerializer):
    otp = OTPField()


class LoginSerializer(EmailSerializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False, required=False, allow_blank=True, allow_null=True)
    time_zone = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    @sensitive_variables("password")
    def validate(self, attrs):
        password = attrs.get("password")
        user = lookup_patient(attrs["email"])
        if not user or not user.is_active or not isinstance(password, str) or not password or len(password) > 1024:
            User().set_password((password if isinstance(password, str) else "")[:128])
            raise AuthenticationFailed(DENIED, code="invalid_credentials")
        now = timezone.now()
        if user.locked_until and user.locked_until > now:
            User().set_password(password[:128])
            raise AuthenticationFailed(DENIED, code="invalid_credentials")
        if user.locked_until:
            user.failed_logins, user.locked_until = 0, None
        if not user.check_password(password):
            user.failed_logins += 1
            if user.failed_logins >= 5:
                user.locked_until = now + timedelta(minutes=15)
                logger.warning("Account locked due to failed logins for user_id=%s", user.pk)
            user.save(update_fields=["failed_logins", "locked_until"])
            raise AuthenticationFailed(DENIED, code="invalid_credentials")
        user.failed_logins, user.locked_until = 0, None
        user.time_zone = detected_time_zone(attrs.get("time_zone")) or user.time_zone
        user.save(update_fields=["failed_logins", "locked_until", "time_zone"])
        refresh = RefreshToken.for_user(user)
        return {
            "message": "تم تسجيل الدخول.",
            "access": str(refresh.access_token),
            "refresh": str(refresh),
        }


class RefreshTokenSerializer(TokenRefreshSerializer):
    default_error_messages = {**TokenRefreshSerializer.default_error_messages, "invalid": "بيانات الطلب غير صالحة."}
    refresh = serializers.CharField(
        error_messages=dict.fromkeys(("required", "blank", "invalid"), "رمز التحديث غير صالح."),
    )


class LogoutSerializer(TokenBlacklistSerializer):
    default_error_messages = {"invalid": "بيانات الطلب غير صالحة."}
    refresh = serializers.CharField(
        write_only=True,
        error_messages=dict.fromkeys(("required", "blank", "invalid"), "رمز التحديث غير صالح."),
    )


class ResetCodeSerializer(EmailSerializer):
    otp = OTPField()


class ResetTokenSerializer(MessageSerializer):
    reset_token = serializers.CharField()


class ResetPasswordSerializer(EmailSerializer):
    reset_token = serializers.CharField(
        max_length=256,
        error_messages=dict.fromkeys(("required", "blank", "invalid", "max_length"), INVALID),
    )
    new_password = StrongPasswordField()

    def validate(self, attrs):
        validate_strong_password(attrs["new_password"], user=User(email=attrs["email"]), field="new_password")
        return attrs


class PreferencesSerializer(AccountInputSerializer):
    time_zone = serializers.CharField(
        required=False,
        allow_blank=True,
        error_messages={"invalid": "المنطقة الزمنية غير صالحة."},
    )

    def validate_time_zone(self, name):
        if name and not detected_time_zone(name):
            raise serializers.ValidationError("المنطقة الزمنية غير صالحة.")
        return name


class ChangeEmailSerializer(AccountInputSerializer):
    new_email = NormalizedEmailField()


class ConfirmEmailSerializer(ChangeEmailSerializer):
    otp = OTPField()


class ChangePasswordSerializer(AccountInputSerializer):
    current_password = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
        max_length=1024,
        error_messages=dict.fromkeys(("required", "blank", "invalid", "max_length"), "تعذّر التحقق من كلمة المرور الحالية."),
    )
    new_password = StrongPasswordField()


class RequestDeletionSerializer(AccountInputSerializer):
    confirm = serializers.BooleanField(
        error_messages=dict.fromkeys(("required", "null", "invalid"), "يجب تأكيد رغبتك بحذف الحساب."),
    )

    def validate_confirm(self, value):
        if value is not True:
            raise serializers.ValidationError("يجب تأكيد رغبتك بحذف الحساب.")
        return value


class AccountDeleteSerializer(AccountInputSerializer):
    otp = OTPField()
