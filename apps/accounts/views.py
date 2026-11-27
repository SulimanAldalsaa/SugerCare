import secrets
from datetime import timedelta

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.openapi import AutoSchema
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import MethodNotAllowed, ParseError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.throttling import BaseThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.tokens import RefreshToken as JWTRefreshToken

from .models import DeletedAccount, RefreshToken, TokenSession, User, VerificationCode, digest
from . import serializers

GENERIC = "إذا كان الطلب مؤهلاً، يمكنك متابعة التحقق من بريدك."
INVALID = "رمز التحقق غير صالح أو انتهت صلاحيته."
DENIED = "تعذّر تسجيل الدخول بهذه البيانات."


ERRORS = {
    400: ("invalid_request", "بيانات الطلب غير صالحة."),
    401: ("unauthorized", "يرجى تسجيل الدخول."),
    403: ("forbidden", "تعذّر التحقق من صلاحية الطلب."),
    404: ("not_found", "المسار المطلوب غير موجود."),
    405: ("method_not_allowed", "طريقة الطلب غير مدعومة."),
    413: ("request_too_large", "حجم الطلب أكبر من المسموح."),
    429: ("rate_limited", "طلبات كثيرة. حاول لاحقاً."),
    503: ("delivery_unavailable", "تعذّر إرسال رمز التحقق."),
    500: ("server_error", "تعذّر إتمام الطلب. حاول لاحقاً."),
}


def reply(message, status=200, **fields):
    if status >= 400:
        fields.setdefault("code", ERRORS.get(status, ("request_failed", ""))[0])
    return JsonResponse({"message": message, **fields}, status=status)


def json_api_errors(get_response):
    def middleware(request):
        response = get_response(request)
        if request.path_info.startswith(("/accounts/", "/api/")) and response.status_code >= 400:
            if not response.get("Content-Type", "").startswith("application/json"):
                code, message = ERRORS.get(response.status_code, ("request_failed", "تعذّر إتمام الطلب."))
                body = JsonResponse({"code": code, "message": message})
                response.content = body.content
                response["Content-Type"] = body["Content-Type"]
                response["Content-Length"] = str(len(response.content))
        return response
    return middleware


@never_cache
@ensure_csrf_cookie
@require_GET
def csrf_cookie(request):
    return HttpResponse(status=204)


class BearerAuthentication(JWTAuthentication):
    def authenticate(self, request):
        credentials = super().authenticate(request)
        if credentials is None:
            return None
        user, token = credentials
        interactive = request.headers.get("X-Background-Request") != "1"
        session = TokenSession.active(user.pk, token.get("sid"), record_activity=interactive)
        if session is None:
            raise InvalidToken()
        return session.user, session

    def authenticate_header(self, request):
        return "Bearer"


class BearerAuthSchema(OpenApiAuthenticationExtension):
    target_class = BearerAuthentication
    name = "bearerAuth"

    def get_security_definition(self, auto_schema):
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}


def token_response(user, session=None):
    refresh = JWTRefreshToken.for_user(user)
    if session is None:
        session = TokenSession.objects.create(user=user, expires=refresh.current_time + refresh.lifetime)
    refresh["sid"] = session.pk
    refresh["exp"] = int(session.expires.timestamp())
    cookie = str(refresh)
    RefreshToken.objects.create(session=session, digest=digest(cookie))
    response = reply("تم تسجيل الدخول.", access_token=str(refresh.access_token))
    response.set_cookie("sc_refresh", cookie, secure=True, httponly=True, samesite="Strict",
                        path=reverse("api-auth-refresh"), expires=session.expires)
    return response


class PublicRequestThrottle(BaseThrottle):
    def allow_request(self, request, view):
        minute = int(timezone.now().timestamp()) // 60
        key = f"accounts:{minute}:{digest(request.META.get('REMOTE_ADDR', ''))}"
        cache.add(key, 0, timeout=65)
        return cache.incr(key) <= 60


class AccountJSONParser(JSONParser):
    # Existing clients may omit JSON's content type. Always parse the body as JSON.
    media_type = "*/*"

    def parse(self, stream, media_type=None, parser_context=None):
        data = super().parse(stream, media_type, parser_context)
        if isinstance(data, dict) and "time_zone" in data and getattr(parser_context["view"], "detect_time_zone", False):
            data["time_zone"] = serializers.detected_time_zone(data["time_zone"])
        if not isinstance(data, dict) or any(not isinstance(v, (str, bool)) for v in data.values()):
            raise ParseError()
        return data


# The lock acquired by bearer authentication must cover the action as well.
@method_decorator([never_cache, csrf_protect, sensitive_variables(), transaction.atomic], name="dispatch")
class AccountAPIView(APIView):
    parser_classes = [AccountJSONParser]
    renderer_classes = [JSONRenderer]
    http_method_names = ["get", "post", "patch", "put", "delete"]

    def initial(self, request, *args, **kwargs):
        method = request.method.lower()
        if method not in self.http_method_names or not hasattr(self, method):
            raise MethodNotAllowed(request.method)
        # Validate even on actions such as logout which do not read any fields.
        request.data
        super().initial(request, *args, **kwargs)

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        code, message = ERRORS.get(response.status_code, ("request_failed", "تعذّر إتمام الطلب."))
        response.data = {"code": code, "message": message}
        return response


def value(data, field):
    item = data.get(field)
    return item if isinstance(item, str) else ""


def address(data, field="email"):
    email = value(data, field).strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        return ""
    return email if len(email) <= 254 else ""


def password_ok(password):
    return (8 <= len(password) <= 1024 and any(c.isupper() for c in password)
            and any(c.islower() for c in password) and any(c.isdigit() for c in password)
            and any(not (c.isalnum() or c.isspace()) for c in password))


def lookup(email):
    return User.objects.select_for_update().filter(email__iexact=email, is_staff=False, is_superuser=False).first()


def expired_pending(user):
    return user and user.pending_registration and user.date_joined <= timezone.now() - timedelta(days=7)


def replace_password(user, password):
    if not password_ok(password):
        return reply("كلمة المرور الجديدة لا تستوفي الشروط.", 400, field="new_password")
    user.set_password(password)
    user.failed_logins, user.locked_until = 0, None
    user.save(update_fields=["password", "failed_logins", "locked_until"])
    user.challenges.all().update(digest="", reset_digest="")
    user.token_sessions.all().delete()
    return reply("تم تحديث كلمة المرور. سجّل الدخول من جديد.")


class PublicAccountView(AccountAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [PublicRequestThrottle]


class PatientAccountView(AccountAPIView):
    authentication_classes = [BearerAuthentication]
    permission_classes = [IsAuthenticated]


class RegisterView(PublicAccountView):
    detect_time_zone = True

    @extend_schema(request={"application/json": serializers.RegistrationSerializer}, responses={202: serializers.MessageSerializer})
    def post(self, request):
        registration = serializers.RegistrationSerializer(data=request.data)
        if not registration.is_valid():
            field, errors = next(iter(registration.errors.items()))
            return reply(str(errors[0]), 400, field=field)
        email = registration.validated_data["email"]
        password = registration.validated_data["password"]
        if not password_ok(password):
            return reply("كلمة المرور لا تستوفي الشروط.", 400, field="password")
        user = lookup(email)
        if expired_pending(user):
            user.delete()
            user = None
        if not user:
            try:
                with transaction.atomic():
                    user = User.objects.create_user(email, password, pending_registration=True, time_zone=registration.validated_data.get("time_zone", ""))
            except IntegrityError:
                request.session["registration"] = secrets.token_hex(32)
                return reply(GENERIC, 202)
            VerificationCode.issue_code(user, "register", email)
            matching_attempt = True
        else:
            matching_attempt = user.check_password(password) and user.pending_registration
        # Bind OTP-only activation to the browser which supplied the pending credential.
        request.session["registration"] = digest(f"registration:{user.pk}:{user.password}") if matching_attempt else secrets.token_hex(32)
        return reply(GENERIC, 202)


class ResendCodeView(PublicAccountView):
    @extend_schema(request={"application/json": serializers.EmailSerializer}, responses={202: serializers.MessageSerializer})
    def post(self, request):
        user = lookup(address(request.data))
        if user and user.pending_registration and not expired_pending(user):
            VerificationCode.issue_code(user, "register", user.email)
        return reply(GENERIC, 202)


class VerifyEmailView(PublicAccountView):
    @extend_schema(request={"application/json": serializers.VerifyEmailSerializer}, responses={200: serializers.MessageSerializer})
    def post(self, request):
        password = value(request.data, "password")
        user = lookup(address(request.data))
        if not user or not user.pending_registration or expired_pending(user):
            return reply(INVALID, 400)
        bound = secrets.compare_digest(request.session.get("registration", ""), digest(f"registration:{user.pk}:{user.password}"))
        if (password or not bound) and not password_ok(password):
            return reply(INVALID, 400)
        if not VerificationCode.consume_code(user, "register", value(request.data, "otp")):
            return reply(INVALID, 400)
        user.is_active, user.pending_registration = True, False
        if password:
            user.set_password(password)
        user.save(update_fields=["password", "is_active", "pending_registration"])
        request.session.pop("registration", None)
        return reply("تم تفعيل حسابك. يمكنك تسجيل الدخول.")


class LoginView(PublicAccountView):
    detect_time_zone = True

    @extend_schema(request={"application/json": serializers.LoginSerializer}, responses={201: serializers.AccessTokenSerializer})
    def post(self, request):
        user = lookup(address(request.data))
        password = value(request.data, "password")
        if not user or not user.is_active:
            User().set_password(password)
            return reply(DENIED, 401)
        now = timezone.now()
        if user.locked_until and user.locked_until > now:
            return reply(DENIED, 401)
        if user.locked_until:
            user.failed_logins, user.locked_until = 0, None
        if not user.check_password(password):
            user.failed_logins += 1
            if user.failed_logins >= 5:
                user.locked_until = now + timedelta(minutes=15)
            user.save(update_fields=["failed_logins", "locked_until"])
            return reply(DENIED, 401)
        user.failed_logins, user.locked_until = 0, None
        user.time_zone = request.data.get("time_zone") or user.time_zone
        user.save(update_fields=["failed_logins", "locked_until", "time_zone"])
        response = token_response(user)
        response.status_code = 201
        response["Location"] = reverse("api-auth-logout")
        return response


class LogoutView(PatientAccountView):
    @extend_schema(request=None, responses={200: serializers.MessageSerializer})
    def delete(self, request):
        request.auth.delete()
        response = reply("تم تسجيل الخروج.")
        response.delete_cookie("sc_refresh", path=reverse("api-auth-refresh"), samesite="Strict")
        return response


class RefreshTokenView(PublicAccountView):
    @extend_schema(request=None, responses={200: serializers.AccessTokenSerializer})
    def post(self, request):
        cookie = request.COOKIES.get("sc_refresh", "")
        try:
            refresh = JWTRefreshToken(cookie)
        except TokenError:
            return reply("يرجى تسجيل الدخول.", 401)
        session = TokenSession.active(refresh.get("sub"), refresh.get("sid"))
        if session:
            issued = RefreshToken.objects.filter(session=session, digest=digest(cookie))
            if issued.filter(used=False).update(used=True):
                return token_response(session.user, session)
            if issued.exists():
                session.delete()
        return reply("يرجى تسجيل الدخول.", 401)


class ForgotPasswordView(PublicAccountView):
    @extend_schema(request={"application/json": serializers.EmailSerializer}, responses={202: serializers.MessageSerializer})
    def post(self, request):
        user = lookup(address(request.data))
        if user and user.is_active:
            VerificationCode.issue_code(user, "recover", user.email)
        return reply(GENERIC, 202)


class VerifyResetCodeView(PublicAccountView):
    @extend_schema(request={"application/json": serializers.ResetCodeSerializer}, responses={200: serializers.ResetTokenSerializer})
    def post(self, request):
        user = lookup(address(request.data))
        verification_code = VerificationCode.consume_code(user if user and user.is_active else None, "recover", value(request.data, "otp"))
        if not verification_code:
            return reply(INVALID, 400)
        grant = secrets.token_urlsafe(40)
        verification_code.reset_digest = digest(grant)
        verification_code.save(update_fields=["reset_digest"])
        return reply("أدخل كلمة المرور الجديدة.", reset_token=grant)


class ResetPasswordView(PublicAccountView):
    @extend_schema(request={"application/json": serializers.ResetPasswordSerializer}, responses={200: serializers.MessageSerializer})
    def post(self, request):
        user = lookup(address(request.data))
        if not user or not user.is_active:
            return reply(INVALID, 400)
        valid_grant = user.challenges.filter(
            purpose="recover",
            reset_digest=digest(value(request.data, "reset_token")),
            issued__gt=timezone.now() - timedelta(minutes=10),
        ).exists()
        if not valid_grant:
            return reply(INVALID, 400)
        return replace_password(user, value(request.data, "new_password"))


class AccountDetailSchema(AutoSchema):
    def _get_request_body(self, direction="request"):
        # The generator skips DELETE bodies, but account deletion requires an OTP.
        if self.method == "DELETE":
            otp = {"type": "string", "example": "123456"}
            body = {"type": "object", "properties": {"otp": otp}, "required": ["otp"]}
            return {"required": True, "content": {"application/json": {"schema": body}}}
        return super()._get_request_body(direction)


class AccountDetailView(PatientAccountView):
    schema = AccountDetailSchema()

    @extend_schema(responses=serializers.AccountSerializer)
    def get(self, request):
        return reply("إعدادات الحساب", **serializers.AccountSerializer(request.user).data)

    @extend_schema(request={"application/json": serializers.PreferencesSerializer}, responses=serializers.MessageSerializer)
    def patch(self, request):
        preferences = serializers.PreferencesSerializer(data=request.data)
        if not preferences.is_valid():
            return reply("المنطقة الزمنية غير صالحة.", 400, field="time_zone")
        if "time_zone" in preferences.validated_data:
            request.user.time_zone = preferences.validated_data["time_zone"]
            request.user.save(update_fields=["time_zone"])
        return reply("تم حفظ التفضيلات.")

    @extend_schema(responses=serializers.MessageSerializer, description='Send the verification code as JSON, e.g. {"otp": "123456"}.')
    def delete(self, request):
        if not VerificationCode.consume_code(request.user, "delete", value(request.data, "otp")):
            return reply(INVALID, 400)
        DeletedAccount.objects.create(owner_id=request.user.pk, owner_joined=request.user.date_joined)
        request.user.delete()
        return reply("تم حذف حسابك وبياناته.")


class ChangeEmailView(PatientAccountView):
    @extend_schema(request={"application/json": serializers.ChangeEmailSerializer}, responses={202: serializers.MessageSerializer})
    def post(self, request):
        email = address(request.data, "new_email")
        if not email:
            return reply("أدخل بريداً إلكترونياً صالحاً.", 400)
        if not User.objects.filter(email__iexact=email).exists():
            VerificationCode.issue_code(request.user, "email", email)
        return reply(GENERIC, 202)


class ConfirmEmailView(PatientAccountView):
    @extend_schema(request={"application/json": serializers.ConfirmEmailSerializer}, responses={200: serializers.MessageSerializer})
    def post(self, request):
        user = request.user
        verification_code = VerificationCode.consume_code(user, "email", value(request.data, "otp"), target=address(request.data, "new_email"))
        if not verification_code:
            return reply(INVALID, 400)
        user.email = verification_code.target
        try:
            with transaction.atomic():
                user.save(update_fields=["email"])
        except IntegrityError:
            return reply(INVALID, 400)
        user.challenges.all().update(digest="", reset_digest="")
        user.token_sessions.all().delete()
        return reply("تم تغيير البريد. سجّل الدخول من جديد.")


class ChangePasswordView(PatientAccountView):
    @extend_schema(request={"application/json": serializers.ChangePasswordSerializer}, responses={200: serializers.MessageSerializer})
    def put(self, request):
        if not request.user.check_password(value(request.data, "current_password")):
            return reply("تعذّر التحقق من كلمة المرور الحالية.", 400)
        return replace_password(request.user, value(request.data, "new_password"))


class RequestDeletionCodeView(PatientAccountView):
    @extend_schema(request={"application/json": serializers.RequestDeletionSerializer}, responses={202: serializers.MessageSerializer})
    def post(self, request):
        if request.data.get("confirm") is not True:
            return reply("يجب تأكيد رغبتك بحذف الحساب.", 400)
        delivered = VerificationCode.issue_code(request.user, "delete", request.user.email)
        if delivered is None:
            return reply("بلغت حد طلبات الرمز. حاول لاحقاً.", 429)
        if not delivered:
            return reply("تعذّر إرسال رمز التحقق. حاول لاحقاً.", 503)
        return reply("تم قبول طلب إرسال رمز التحقق.", 202)
