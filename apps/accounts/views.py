import logging

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from rest_framework.exceptions import APIException, AuthenticationFailed, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle
from rest_framework.views import APIView, exception_handler
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from .middleware import ERRORS
from .models import User, digest, is_patient_active

logger = logging.getLogger(__name__)

GENERIC = "إذا كان الطلب مؤهلاً، يمكنك متابعة التحقق من بريدك."
INVALID = "رمز التحقق غير صالح أو انتهت صلاحيته."


class DeliveryUnavailable(APIException):
    status_code = 503
    default_detail = "تعذّر إرسال رمز التحقق. حاول لاحقاً."
    default_code = "delivery_unavailable"


class RateLimited(APIException):
    status_code = 429
    default_detail = "بلغت حد طلبات الرمز. حاول لاحقاً."
    default_code = "rate_limited"


def _first_error(detail):
    if isinstance(detail, dict):
        field, item = next(iter(detail.items()))
        nested_field, message = _first_error(item)
        return (nested_field or (None if field == "non_field_errors" else field)), message
    if isinstance(detail, list) and detail:
        return _first_error(detail[0])
    return None, str(detail)


def api_exception_handler(exc, context):
    """Normalize DRF exceptions into consistent Arabic JSON error responses."""
    response = exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, ValidationError):
        field, message = _first_error(response.data)
        payload = {"code": "invalid_request", "message": message}
        if field:
            payload["field"] = field
        response.data = payload
        return response
    if isinstance(exc, (DeliveryUnavailable, RateLimited)):
        response.data = {"code": exc.default_code, "message": str(exc.detail)}
        return response
    if isinstance(exc, AuthenticationFailed) and exc.get_codes() == "invalid_credentials":
        response.data = {"code": "unauthorized", "message": str(exc.detail)}
        return response
    code, message = ERRORS.get(response.status_code, ("request_failed", "تعذّر إتمام الطلب."))
    response.data = {"code": code, "message": message}
    return response


class IsPatient(IsAuthenticated):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and is_patient_active(request.user)


class PublicRequestThrottle(BaseThrottle):
    """Per-scope per-minute IP rate limiter backed by Django cache and DRF NUM_PROXIES."""

    scope_limits = {"login": 30, "register": 30, "recover": 30, "verify": 30}
    default_limit = 60

    def allow_request(self, request, view):
        scope = getattr(view, "throttle_scope", "public")
        limit = self.scope_limits.get(scope, self.default_limit)
        minute = int(timezone.now().timestamp()) // 60
        ident = self.get_ident(request) or ""
        key = f"accounts:{scope}:{minute}:{digest(ident)}"
        cache.add(key, 0, timeout=65)
        return cache.incr(key) <= limit


@method_decorator([never_cache, transaction.atomic], name="dispatch")
class AccountAPIView(APIView):
    http_method_names = ["get", "post", "patch"]


class PublicAccountView(AccountAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [PublicRequestThrottle]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


class PatientAccountView(AccountAPIView):
    permission_classes = [IsPatient]


def lookup_patient(email):
    if not email:
        return None
    return User.objects.select_for_update().filter(email__iexact=email, is_staff=False, is_superuser=False).first()


def locked_patient(request):
    """Acquire an exclusive lock on the authenticated patient row for mutations."""
    return User.objects.select_for_update().get(pk=request.user.pk)


def revoke_user_tokens(user):
    tokens = OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True)
    BlacklistedToken.objects.bulk_create([BlacklistedToken(token=token) for token in tokens], ignore_conflicts=True)


@sensitive_variables("password")
def replace_password(user, password):
    user.set_password(password)
    user.failed_logins, user.locked_until = 0, None
    user.save(update_fields=["password", "failed_logins", "locked_until"])
    user.challenges.all().update(digest="", reset_digest="", reset_issued=None)
    revoke_user_tokens(user)
    logger.info("Password updated and tokens revoked for user_id=%s", user.pk)
    return Response({"message": "تم تحديث كلمة المرور. سجّل الدخول من جديد."})
