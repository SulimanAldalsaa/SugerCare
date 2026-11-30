import logging

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from . import serializers
from .models import User, VerificationCode, reset_key
from .views import (
    GENERIC, INVALID, DeliveryUnavailable, PatientAccountView, RateLimited,
    expired_pending, locked_patient, replace_password, revoke_user_tokens,
)

logger = logging.getLogger(__name__)


class AccountDetailView(PatientAccountView):
    @extend_schema(responses={200: serializers.AccountDetailSerializer})
    def get(self, request):
        data = serializers.AccountDetailSerializer(
            {"message": "إعدادات الحساب", "email": request.user.email, "time_zone": request.user.time_zone}
        ).data
        return Response(data)


class AccountPreferencesView(PatientAccountView):
    @extend_schema(request=serializers.PreferencesSerializer, responses={200: serializers.MessageSerializer})
    def patch(self, request):
        serializer = serializers.PreferencesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if "time_zone" in serializer.validated_data:
            request.user.time_zone = serializer.validated_data["time_zone"]
            request.user.save(update_fields=["time_zone"])
        return Response({"message": "تم حفظ التفضيلات."})


class DeleteAccountView(PatientAccountView):
    throttle_scope = "verify"

    @extend_schema(request=serializers.AccountDeleteSerializer, responses={200: serializers.MessageSerializer})
    @sensitive_variables("otp")
    def post(self, request):
        serializer = serializers.AccountDeleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = locked_patient(request)
        if not VerificationCode.consume_code(user, "delete", serializer.validated_data["otp"]):
            raise ValidationError({"otp": INVALID})
        revoke_user_tokens(user)
        user_id = user.pk
        logger.info("Account deleted for user_id=%s", user_id)
        user.delete()
        cache.delete(reset_key(user_id))
        return Response({"message": "تم حذف حسابك وبياناته."})


class ChangeEmailView(PatientAccountView):
    throttle_scope = "email_change"

    @extend_schema(request=serializers.ChangeEmailSerializer, responses={202: serializers.MessageSerializer})
    def post(self, request):
        serializer = serializers.ChangeEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["new_email"]
        user = locked_patient(request)
        existing = User.objects.select_for_update().filter(email__iexact=email).first()
        if expired_pending(existing):
            existing.delete()
            existing = None
        if not existing:
            VerificationCode.issue_code(user, "email", email)
        return Response({"message": GENERIC}, status=202)


class ConfirmEmailView(PatientAccountView):
    throttle_scope = "verify"

    @extend_schema(request=serializers.ConfirmEmailSerializer, responses={200: serializers.MessageSerializer})
    @sensitive_variables("otp")
    def post(self, request):
        serializer = serializers.ConfirmEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new_email = serializer.validated_data["new_email"]
        otp = serializer.validated_data["otp"]
        user = locked_patient(request)
        verification_code = VerificationCode.consume_code(user, "email", otp, target=new_email)
        if not verification_code:
            raise ValidationError({"otp": INVALID})
        user.email = verification_code.target
        try:
            with transaction.atomic():
                user.save(update_fields=["email"])
        except IntegrityError:
            raise ValidationError({"new_email": INVALID})
        user.challenges.all().update(digest="")
        revoke_user_tokens(user)
        cache.delete(reset_key(user.pk))
        logger.info("Email changed and tokens revoked for user_id=%s", user.pk)
        return Response({"message": "تم تغيير البريد. سجّل الدخول من جديد."})


class ChangePasswordView(PatientAccountView):
    throttle_scope = "password_change"

    @extend_schema(request=serializers.ChangePasswordSerializer, responses={200: serializers.MessageSerializer})
    @sensitive_variables("current_password", "new_password")
    def post(self, request):
        serializer = serializers.ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        current_password = serializer.validated_data["current_password"]
        new_password = serializer.validated_data["new_password"]
        user = locked_patient(request)
        if not user.check_password(current_password):
            raise ValidationError({"current_password": "تعذّر التحقق من كلمة المرور الحالية."})
        serializers.validate_strong_password(new_password, user=user, field="new_password")
        return replace_password(user, new_password)


class RequestDeletionCodeView(PatientAccountView):
    throttle_scope = "account_delete"
    @extend_schema(request=serializers.RequestDeletionSerializer, responses={202: serializers.MessageSerializer})
    def post(self, request):
        serializer = serializers.RequestDeletionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = locked_patient(request)
        delivered = VerificationCode.issue_code(user, "delete", user.email)
        if delivered is None:
            raise RateLimited()
        if not delivered:
            raise DeliveryUnavailable()
        return Response({"message": "تم قبول طلب إرسال رمز التحقق."}, status=202)
