import logging
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from rest_framework.exceptions import APIException, AuthenticationFailed, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView, exception_handler
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from .middleware import ERRORS
from .models import User, is_patient_active, reset_key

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


class ResourceNotFound(APIException):
    status_code = 404
    default_detail = "العنصر المطلوب غير موجود."
    default_code = "not_found"


class ResourceConflict(APIException):
    status_code = 409
    default_detail = "تعارض في حالة الطلب."
    default_code = "conflict"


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
    if isinstance(exc, (DeliveryUnavailable, RateLimited, ResourceNotFound, ResourceConflict)) or getattr(
        exc, "preserve_api_detail", False
    ):
        raw_code = exc.get_codes()
        code = raw_code if isinstance(raw_code, str) else exc.default_code
        response.data = {"code": code, "message": str(exc.detail)}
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


@method_decorator([never_cache, transaction.atomic], name="dispatch")
class AccountAPIView(APIView):
    http_method_names = ["get", "post", "patch"]


class PublicAccountView(AccountAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


class PatientAccountView(AccountAPIView):
    permission_classes = [IsPatient]


def lookup_patient(email):
    if not email:
        return None
    return User.objects.select_for_update().filter(email__iexact=email, is_staff=False, is_superuser=False).first()


def expired_pending(user):
    return bool(user and user.pending_registration and user.date_joined <= timezone.now() - timedelta(days=7))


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
    user.challenges.all().update(digest="")
    revoke_user_tokens(user)
    cache.delete(reset_key(user.pk))
    logger.info("Password updated and tokens revoked for user_id=%s", user.pk)
    return Response({"message": "تم تحديث كلمة المرور. سجّل الدخول من جديد."})
