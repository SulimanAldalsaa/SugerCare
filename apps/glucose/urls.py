from django.urls import path

from . import views

urlpatterns = [
    path("glucose", views.GlucoseListCreateView.as_view(), name="api-glucose-list-create"),
    path("glucose/preferences", views.GlucosePreferenceView.as_view(), name="api-glucose-preferences"),
    path("glucose/<int:pk>", views.GlucoseDetailView.as_view(), name="api-glucose-detail"),
]
