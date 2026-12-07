from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils.cache import patch_vary_headers


ERRORS = {
    400: ("invalid_request", "بيانات الطلب غير صالحة."),
    401: ("unauthorized", "يرجى تسجيل الدخول."),
    403: ("forbidden", "تعذّر التحقق من صلاحية الطلب."),
    404: ("not_found", "المسار المطلوب غير موجود."),
    405: ("method_not_allowed", "طريقة الطلب غير مدعومة."),
    409: ("conflict", "تعارض في حالة الطلب."),
    429: ("rate_limited", "طلبات كثيرة. حاول لاحقاً."),
    503: ("delivery_unavailable", "تعذّر إرسال رمز التحقق."),
    500: ("server_error", "تعذّر إتمام الطلب. حاول لاحقاً."),
}


def cors_middleware(get_response):
    """Attach strict allowlist CORS headers for browser SPA origins."""
    def middleware(request):
        origin = request.headers.get("Origin")
        allowed = getattr(settings, "CORS_ALLOWED_ORIGINS", [])
        origin_allowed = bool(origin and origin in allowed)

        if request.method == "OPTIONS" and origin_allowed and "Access-Control-Request-Method" in request.headers:
            response = HttpResponse(status=204)
        else:
            response = get_response(request)

        if allowed:
            patch_vary_headers(response, ("Origin",))
        if origin_allowed:
            response["Access-Control-Allow-Origin"] = origin
            response["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
            response["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            response["Access-Control-Max-Age"] = "600"
        return response

    return middleware


def json_api_errors(get_response):
    """Ensure API error responses return consistent JSON payloads."""
    def middleware(request):
        response = get_response(request)
        if request.path_info.startswith("/api/") and response.status_code >= 400:
            if settings.DEBUG and response.status_code >= 500:
                return response
            if not response.get("Content-Type", "").startswith("application/json"):
                code, message = ERRORS.get(response.status_code, ("request_failed", "تعذّر إتمام الطلب."))
                body = JsonResponse({"code": code, "message": message})
                response.content = body.content
                response["Content-Type"] = body["Content-Type"]
                response["Content-Length"] = str(len(response.content))
        return response

    return middleware
