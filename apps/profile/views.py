import logging

from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from apps.accounts.views import PatientAccountView, ResourceConflict, ResourceNotFound, locked_patient

from . import serializers
from .models import PatientHealthProfile

logger = logging.getLogger(__name__)


class ProfileView(PatientAccountView):
    @extend_schema(responses={200: serializers.ProfileDetailSerializer})
    def get(self, request):
        profile = PatientHealthProfile.objects.filter(account=request.user).first()
        if not profile:
            raise ResourceNotFound("لم يتم إنشاء الملف الصحي بعد.")
        return Response(serializers.ProfileDetailSerializer(profile, message="تم استرجاع الملف الصحي.").data)

    @extend_schema(request=serializers.ProfileWriteSerializer, responses={201: serializers.ProfileDetailSerializer})
    def post(self, request):
        user = locked_patient(request)
        if PatientHealthProfile.objects.filter(account=user).exists():
            raise ResourceConflict("تم إنشاء الملف الصحي مسبقاً.", code="profile_exists")
        serializer = serializers.ProfileWriteSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        profile = serializer.save(account=user)
        logger.info("Health profile created for user_id=%s", user.pk)
        return Response(
            serializers.ProfileDetailSerializer(profile, message="تم إنشاء الملف الصحي.").data,
            status=201,
        )

    @extend_schema(request=serializers.ProfileWriteSerializer, responses={200: serializers.ProfileDetailSerializer})
    def patch(self, request):
        user = locked_patient(request)
        profile = PatientHealthProfile.objects.select_for_update().filter(account=user).first()
        if not profile:
            raise ResourceNotFound("لم يتم إنشاء الملف الصحي بعد.")
        serializer = serializers.ProfileWriteSerializer(
            profile,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        profile = serializer.save()
        logger.info("Health profile updated for user_id=%s", user.pk)
        return Response(serializers.ProfileDetailSerializer(profile, message="تم تحديث الملف الصحي.").data)
