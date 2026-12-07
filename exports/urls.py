from django.urls import path

from . import views

urlpatterns = [
    path("exports/glucose-csv", views.GlucoseCsvExportCreateView.as_view(), name="api-exports-glucose-csv"),
    path("exports/<str:export_id>/download", views.GlucoseCsvDownloadView.as_view(), name="api-exports-download"),
]
