from rest_framework.settings import api_settings
from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle, UserRateThrottle

from .models import digest


class _HashedThrottleMixin:
    """Resolve DRF throttle rates dynamically and keep raw IPs out of cache keys."""

    @property
    def THROTTLE_RATES(self):
        return api_settings.DEFAULT_THROTTLE_RATES

    def hashed_ip(self, request):
        return digest(self.get_ident(request) or "")


class HashedAnonRateThrottle(_HashedThrottleMixin, AnonRateThrottle):
    """Apply DRF's sliding anonymous IP limit using HMAC-hashed IP keys."""

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            return None
        return self.cache_format % {"scope": self.scope, "ident": self.hashed_ip(request)}


class PatientUserRateThrottle(_HashedThrottleMixin, UserRateThrottle):
    """Apply DRF's sliding per-user limit for authenticated patients only."""

    def get_cache_key(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return None
        return self.cache_format % {"scope": self.scope, "ident": request.user.pk}


class HashedScopedRateThrottle(_HashedThrottleMixin, ScopedRateThrottle):
    """Apply DRF per-endpoint throttle scopes with user-ID or hashed-IP keys."""

    def get_cache_key(self, request, view):
        ident = (
            f"user:{request.user.pk}"
            if request.user and request.user.is_authenticated
            else self.hashed_ip(request)
        )
        return self.cache_format % {"scope": self.scope, "ident": ident}
