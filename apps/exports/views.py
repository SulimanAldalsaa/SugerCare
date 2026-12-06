from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.response import Response

from apps.accounts.models import User, is_patient_active
from apps.accounts.views import PatientAccountView

from . import serializers
from .services import create_glucose_csv_export, load_export_for_download


def _locked_active_patient(request):
    user = User.objects.select_for_update().filter(pk=request.user.pk).first()
    if not is_patient_active(user):
        raise AuthenticationFailed("يرجى تسجيل الدخول.")
    return user


class GlucoseCsvExportCreateView(PatientAccountView):
    http_method_names = ["post"]

    @extend_schema(
        operation_id="exports_glucose_csv_create",
        request=serializers.ExportCreateSerializer,
        responses={
            200: serializers.ExportCreateResponseSerializer,
            201: serializers.ExportCreateResponseSerializer,
        },
    )
    def post(self, request):
        serializer = serializers.ExportCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = _locked_active_patient(request)
        payload, status_code = create_glucose_csv_export(
            user,
            start_date=serializer.validated_data["start_date"],
            end_date=serializer.validated_data["end_date"],
            request=request,
        )
        return Response(payload, status=status_code)


class GlucoseCsvDownloadView(PatientAccountView):
    http_method_names = ["get"]

    @extend_schema(
        operation_id="exports_glucose_csv_download",
        parameters=[
            OpenApiParameter(
                "export_id",
                OpenApiTypes.UUID,
                OpenApiParameter.PATH,
                description="معرّف ملف التصدير المؤقت",
            ),
        ],
        responses={(200, "text/csv"): OpenApiTypes.BINARY},
    )
    def get(self, request, export_id):
        user = _locked_active_patient(request)
        _, csv_bytes, download_file_name = load_export_for_download(user, export_id_raw=export_id)
        response = HttpResponse(csv_bytes, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{download_file_name}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response
