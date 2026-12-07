from django.conf import settings
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path("api/", include("accounts.urls")),
    path("api/", include("profile.urls")),
    path("api/", include("glucose.urls")),
    path("api/", include("dashboard.urls")),
    path("api/", include("analytics.urls")),
    path("api/", include("exports.urls")),
]

if settings.DEBUG:
    urlpatterns += [
        path(
            "api/schema/",
            SpectacularAPIView.as_view(
                authentication_classes=[],
                permission_classes=[],
                throttle_classes=[],
            ),
            name="api-schema",
        ),
        path(
            "swagger/",
            SpectacularSwaggerView.as_view(
                url_name="api-schema",
                authentication_classes=[],
                permission_classes=[],
                throttle_classes=[],
            ),
            name="swagger",
        ),
    ]
