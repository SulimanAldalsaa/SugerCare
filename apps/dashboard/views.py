from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.accounts.views import PatientAccountView

from . import serializers
from .services import build_dashboard_payload


class DashboardView(PatientAccountView):
    http_method_names = ["get"]

    @extend_schema(operation_id="dashboard_retrieve", responses={200: serializers.DashboardResponseSerializer})
    def get(self, request):
        return Response(build_dashboard_payload(request.user, request=request))
