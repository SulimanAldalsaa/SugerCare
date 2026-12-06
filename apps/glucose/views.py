import logging

from django.core.paginator import InvalidPage
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.accounts.views import PatientAccountView, ResourceConflict, ResourceNotFound, locked_patient

from . import serializers
from .models import BloodGlucoseMeasurement, GlucosePreference
from .services import local_date_range_to_utc, preferred_unit_for

logger = logging.getLogger(__name__)


def _ensure_no_unconfirmed_duplicate(*, user, value, entered_unit, context, event_time_utc, confirm_duplicate, exclude_pk=None):
    qs = BloodGlucoseMeasurement.objects.filter(
        account=user,
        value=value,
        entered_unit=entered_unit,
        context=context,
        event_time_utc=event_time_utc,
    )
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists() and not confirm_duplicate:
        raise ResourceConflict(
            "توجد قراءة مطابقة مسجلة بنفس القيمة والوحدة والسياق والوقت. أرسل confirm_duplicate=true للحفظ.",
            code="duplicate_reading",
        )


class GlucosePagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 50

    def paginate_queryset(self, queryset, request, view=None):
        try:
            return super().paginate_queryset(queryset, request, view=view)
        except InvalidPage as exc:
            raise ResourceNotFound("الصفحة المطلوبة غير موجودة.") from exc

    def get_paginated_response(self, data, *, preferred_unit=None, has_filters=False):
        empty_state = None
        if self.page.paginator.count == 0:
            empty_state = (
                "لا توجد قراءات مطابقة لمعايير التصفية المحددة."
                if has_filters
                else "لا توجد قراءات سكر مسجلة بعد."
            )
        return Response(
            {
                "message": "سجل قياسات السكر",
                "preferred_unit": preferred_unit,
                "empty_state": empty_state,
                "count": self.page.paginator.count,
                "next": self.get_next_link(),
                "previous": self.get_previous_link(),
                "results": data,
            }
        )


class GlucosePreferenceView(PatientAccountView):
    http_method_names = ["get", "patch"]

    @extend_schema(responses={200: serializers.GlucosePreferenceReadSerializer})
    def get(self, request):
        return Response({"message": "إعدادات وحدة السكر", "preferred_unit": preferred_unit_for(request.user)})

    @extend_schema(request=serializers.GlucosePreferenceSerializer, responses={200: serializers.GlucosePreferenceReadSerializer})
    def patch(self, request):
        serializer = serializers.GlucosePreferenceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = locked_patient(request)
        pref, _ = GlucosePreference.objects.update_or_create(
            account=user,
            defaults={"preferred_unit": serializer.validated_data["preferred_unit"]},
        )
        logger.info("Glucose unit preference updated for user_id=%s", user.pk)
        return Response({"message": "تم حفظ وحدة العرض المفضلة.", "preferred_unit": pref.preferred_unit})


class GlucoseListCreateView(PatientAccountView):
    http_method_names = ["get", "post"]

    @extend_schema(
        operation_id="glucose_list",
        parameters=[
            serializers.GlucoseHistoryFilterSerializer,
            OpenApiParameter("page", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False),
            OpenApiParameter("page_size", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False),
        ],
        responses={200: serializers.GlucosePaginatedListSerializer},
    )
    def get(self, request):
        filter_serializer = serializers.GlucoseHistoryFilterSerializer(
            data=request.query_params,
            context={"raw_query_params": request.query_params},
        )
        filter_serializer.is_valid(raise_exception=True)
        filters = filter_serializer.validated_data

        preferred_unit = preferred_unit_for(request.user)
        queryset = BloodGlucoseMeasurement.objects.filter(account=request.user)

        has_date_filter = "start_date" in filters
        has_context_filter = "context" in filters
        if has_date_filter:
            utc_start, utc_end = local_date_range_to_utc(filters["start_date"], filters["end_date"], request.user)
            queryset = queryset.filter(event_time_utc__gte=utc_start, event_time_utc__lt=utc_end)
        if has_context_filter:
            queryset = queryset.filter(context=filters["context"])

        queryset = queryset.order_by("-event_time_utc", "-id")
        paginator = GlucosePagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        serializer = serializers.GlucoseMeasurementDetailSerializer(
            page,
            many=True,
            context={"request": request, "preferred_unit": preferred_unit},
        )
        return paginator.get_paginated_response(
            serializer.data,
            preferred_unit=preferred_unit,
            has_filters=has_date_filter or has_context_filter,
        )

    @extend_schema(request=serializers.GlucoseMeasurementWriteSerializer, responses={201: serializers.GlucoseMeasurementResponseSerializer})
    def post(self, request):
        user = locked_patient(request)
        serializer = serializers.GlucoseMeasurementWriteSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data
        _ensure_no_unconfirmed_duplicate(
            user=user,
            value=validated["value"],
            entered_unit=validated["entered_unit"],
            context=validated["context"],
            event_time_utc=validated["event_time_utc"],
            confirm_duplicate=validated.get("confirm_duplicate", False),
        )
        measurement = serializer.save(account=user)
        logger.info("Glucose measurement created for user_id=%s measurement_id=%s", user.pk, measurement.pk)
        detail = serializers.GlucoseMeasurementDetailSerializer(
            measurement,
            context={"request": request, "preferred_unit": preferred_unit_for(user)},
        ).data
        return Response({"message": "تم تسجيل قياس السكر.", "measurement": detail}, status=201)


class GlucoseDetailView(PatientAccountView):
    http_method_names = ["get", "patch", "delete"]

    @extend_schema(responses={200: serializers.GlucoseMeasurementResponseSerializer})
    def get(self, request, pk):
        measurement = BloodGlucoseMeasurement.objects.filter(account=request.user, pk=pk).first()
        if not measurement:
            raise ResourceNotFound("قياس السكر غير موجود.")
        detail = serializers.GlucoseMeasurementDetailSerializer(
            measurement,
            context={"request": request, "preferred_unit": preferred_unit_for(request.user)},
        ).data
        return Response({"message": "تفاصيل قياس السكر", "measurement": detail})

    @extend_schema(request=serializers.GlucoseMeasurementWriteSerializer, responses={200: serializers.GlucoseMeasurementResponseSerializer})
    def patch(self, request, pk):
        user = locked_patient(request)
        measurement = BloodGlucoseMeasurement.objects.select_for_update().filter(account=user, pk=pk).first()
        if not measurement:
            raise ResourceNotFound("قياس السكر غير موجود.")
        serializer = serializers.GlucoseMeasurementWriteSerializer(
            measurement,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data
        _ensure_no_unconfirmed_duplicate(
            user=user,
            value=validated.get("value", measurement.value),
            entered_unit=validated.get("entered_unit", measurement.entered_unit),
            context=validated.get("context", measurement.context),
            event_time_utc=validated.get("event_time_utc", measurement.event_time_utc),
            confirm_duplicate=validated.get("confirm_duplicate", False),
            exclude_pk=measurement.pk,
        )
        measurement = serializer.save()
        logger.info("Glucose measurement updated for user_id=%s measurement_id=%s", user.pk, measurement.pk)
        detail = serializers.GlucoseMeasurementDetailSerializer(
            measurement,
            context={"request": request, "preferred_unit": preferred_unit_for(user)},
        ).data
        return Response({"message": "تم تحديث قياس السكر.", "measurement": detail})

    @extend_schema(responses={200: serializers.GlucoseMessageSerializer})
    def delete(self, request, pk):
        user = locked_patient(request)
        measurement = BloodGlucoseMeasurement.objects.select_for_update().filter(account=user, pk=pk).first()
        if not measurement:
            raise ResourceNotFound("قياس السكر غير موجود.")
        measurement_id = measurement.pk
        measurement.delete()
        logger.info("Glucose measurement deleted for user_id=%s measurement_id=%s", user.pk, measurement_id)
        return Response({"message": "تم حذف قياس السكر."})
