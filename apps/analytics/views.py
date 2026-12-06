from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.accounts.views import PatientAccountView

from . import serializers
from .services import build_analytics_payload


class AnalyticsView(PatientAccountView):
    http_method_names = ["get"]

    @extend_schema(
        operation_id="analytics_retrieve",
        parameters=[serializers.AnalyticsQuerySerializer],
        responses={200: serializers.AnalyticsResponseSerializer},
    )
    def get(self, request):
        query = serializers.AnalyticsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        payload = build_analytics_payload(
            request.user,
            start_date=query.validated_data["start_date"],
            end_date=query.validated_data["end_date"],
            request=request,
        )
        return Response(payload)
