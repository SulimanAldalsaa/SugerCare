from django.conf import settings
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path("api/", include("apps.accounts.urls")),
    path("api/", include("apps.profile.urls")),
    path("api/", include("apps.glucose.urls")),
    path("api/", include("apps.dashboard.urls")),
    path("api/", include("apps.analytics.urls")),
    path("api/", include("apps.exports.urls")),
]

if settings.DEBUG:
    urlpatterns += [
        path("api/schema/", SpectacularAPIView.as_view(authentication_classes=[], permission_classes=[]), name="api-schema"),
        path("swagger/", SpectacularSwaggerView.as_view(url_name="api-schema", authentication_classes=[], permission_classes=[]), name="swagger"),
    ]
