import secrets
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError

from . import serializers
from .models import User, VerificationCode, digest
from .views import (
    GENERIC, INVALID, DeliveryUnavailable, PublicAccountView, lookup_patient,
    replace_password,
)


def expired_pending(user):
    return bool(user and user.pending_registration and user.date_joined <= timezone.now() - timedelta(days=7))


class RegisterView(PublicAccountView):
    throttle_scope = "register"

    @extend_schema(request=serializers.RegistrationSerializer, responses={202: serializers.MessageSerializer})
    @sensitive_variables("password")
    def post(self, request):
        serializer = serializers.RegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        password = serializer.validated_data["password"]
        time_zone = serializers.detected_time_zone(serializer.validated_data.get("time_zone") or "")
        user = lookup_patient(email)
        if expired_pending(user):
            user.delete()
            user = None
        if not user:
            try:
                with transaction.atomic():
                    user = User.objects.create_user(email, password, pending_registration=True, time_zone=time_zone)
                    if VerificationCode.issue_code(user, "register", email) is False:
                        raise DeliveryUnavailable()
            except IntegrityError:
                pass
        return Response({"message": GENERIC}, status=202)


class ResendCodeView(PublicAccountView):
    throttle_scope = "resend"

    @extend_schema(request=serializers.EmailSerializer, responses={202: serializers.MessageSerializer})
    def post(self, request):
        serializer = serializers.EmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = lookup_patient(serializer.validated_data["email"])
        if user and user.pending_registration and not expired_pending(user):
            VerificationCode.issue_code(user, "register", user.email)
        return Response({"message": GENERIC}, status=202)


class VerifyEmailView(PublicAccountView):
    throttle_scope = "verify"

    @extend_schema(request=serializers.VerifyEmailSerializer, responses={200: serializers.MessageSerializer})
    @sensitive_variables("otp")
    def post(self, request):
        serializer = serializers.VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = lookup_patient(serializer.validated_data["email"])
        otp = serializer.validated_data["otp"]
        if (
            not user
            or not user.pending_registration
            or expired_pending(user)
            or not VerificationCode.consume_code(user, "register", otp)
        ):
            raise ValidationError(INVALID)
        user.is_active = True
        user.pending_registration = False
        user.save(update_fields=["is_active", "pending_registration"])
        return Response({"message": "تم تفعيل حسابك. يمكنك تسجيل الدخول."})


class LoginView(PublicAccountView):
    throttle_scope = "login"

    @extend_schema(request=serializers.LoginSerializer, responses={200: serializers.TokenPairSerializer})
    def post(self, request):
        serializer = serializers.LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class LogoutView(PublicAccountView):
    throttle_scope = "logout"

    @extend_schema(request=serializers.LogoutSerializer, responses={200: serializers.MessageSerializer})
    def post(self, request):
        serializer = serializers.LogoutSerializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except TokenError as exc:
            raise InvalidToken() from exc
        return Response({"message": "تم تسجيل الخروج."})


class RefreshTokenView(PublicAccountView):
    throttle_scope = "refresh"

    @extend_schema(request=serializers.RefreshTokenSerializer, responses={200: serializers.TokenRefreshResponseSerializer})
    def post(self, request):
        serializer = serializers.RefreshTokenSerializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except (TokenError, User.DoesNotExist) as exc:
            raise InvalidToken() from exc
        return Response(serializer.validated_data)


class ForgotPasswordView(PublicAccountView):
    throttle_scope = "recover"

    @extend_schema(request=serializers.EmailSerializer, responses={202: serializers.MessageSerializer})
    def post(self, request):
        serializer = serializers.EmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = lookup_patient(serializer.validated_data["email"])
        if user and user.is_active:
            VerificationCode.issue_code(user, "recover", user.email)
        return Response({"message": GENERIC}, status=202)


class VerifyResetCodeView(PublicAccountView):
    throttle_scope = "verify"

    @extend_schema(request=serializers.ResetCodeSerializer, responses={200: serializers.ResetTokenSerializer})
    @sensitive_variables("otp", "grant")
    def post(self, request):
        serializer = serializers.ResetCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = lookup_patient(serializer.validated_data["email"])
        otp = serializer.validated_data["otp"]
        verification_code = VerificationCode.consume_code(user if user and user.is_active else None, "recover", otp)
        if not verification_code:
            raise ValidationError(INVALID)
        grant = secrets.token_urlsafe(40)
        verification_code.reset_digest = digest(grant)
        verification_code.reset_issued = timezone.now()
        verification_code.save(update_fields=["reset_digest", "reset_issued"])
        return Response({"message": "أدخل كلمة المرور الجديدة.", "reset_token": grant})


class ResetPasswordView(PublicAccountView):
    throttle_scope = "recover"

    @extend_schema(request=serializers.ResetPasswordSerializer, responses={200: serializers.MessageSerializer})
    @sensitive_variables("reset_token", "new_password")
    def post(self, request):
        serializer = serializers.ResetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = lookup_patient(serializer.validated_data["email"])
        reset_token = serializer.validated_data["reset_token"]
        new_password = serializer.validated_data["new_password"]
        if (
            not user
            or not user.is_active
            or not user.challenges.filter(
                purpose="recover",
                reset_digest=digest(reset_token),
                reset_issued__gt=timezone.now() - timedelta(minutes=10),
            ).exists()
        ):
            raise ValidationError(INVALID)
        return replace_password(user, new_password)
