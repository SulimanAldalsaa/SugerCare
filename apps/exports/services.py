import csv
import logging
import os
import tempfile
import uuid
from datetime import date, datetime, timedelta, timezone as dt_timezone
from pathlib import Path

from django.db import models
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import APIException, AuthenticationFailed, ValidationError

from apps.accounts.models import is_patient_active
from apps.accounts.views import ResourceNotFound
from apps.common import patient_zone
from apps.glucose.models import BloodGlucoseMeasurement
from apps.glucose.services import format_glucose_value, local_date_range_to_utc, preferred_unit_for

from .models import GlucoseExport, export_temp_dir, remove_export_file, resolve_export_file_path

logger = logging.getLogger(__name__)

EXPORT_LINK_TTL = timedelta(minutes=15)
EXPORT_FILE_MAX_AGE = timedelta(hours=24)
EMPTY_EXPORT_MESSAGE = "لا توجد قراءات سكر مسجلة خلال الفترة المحددة."
CSV_HEADERS = (
    "التاريخ والوقت المحلي",
    "إزاحة التوقيت",
    "الوقت بتوقيت UTC",
    "المنطقة الزمنية",
    "القيمة الأصلية",
    "الوحدة الأصلية",
    "القيمة بالوحدة المفضلة",
    "الوحدة المفضلة",
    "السياق",
)
_FORMULA_PREFIXES = ("=", "+", "-", "@")


class ExportUnavailable(APIException):
    status_code = 503
    default_detail = "تعذّر تجهيز ملف التصدير. حاول لاحقاً."
    default_code = "export_unavailable"
    preserve_api_detail = True


def sanitize_csv_cell(value) -> str:
    """Treat CSV cells beginning with =, +, -, or @ after leading whitespace as text."""
    text = "" if value is None else str(value)
    stripped = text.lstrip()
    if stripped and stripped[0] in _FORMULA_PREFIXES:
        return f"'{text}"
    return text


def _format_utc_offset(offset: timedelta | None) -> str:
    total_minutes = int((offset or timedelta(0)).total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def format_export_timestamps(utc_dt: datetime, user) -> tuple[str, str, str, str]:
    """Return local timestamp with offset, explicit UTC offset label, canonical UTC ISO, and zone."""
    tz = patient_zone(user)
    if tz is None:
        local_dt = utc_dt.astimezone(dt_timezone.utc)
        tz_name = "UTC"
    else:
        local_dt = utc_dt.astimezone(tz)
        tz_name = tz.key
    utc_iso = utc_dt.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
    return local_dt.isoformat(), _format_utc_offset(local_dt.utcoffset()), utc_iso, tz_name


def build_glucose_csv_rows(measurements, *, user, preferred_unit: str) -> list[list[str]]:
    """Build sanitized UTF-8 CSV rows containing only the patient's glucose measurements."""
    rows = [[sanitize_csv_cell(header) for header in CSV_HEADERS]]
    for item in measurements:
        local_iso, offset_label, utc_iso, tz_name = format_export_timestamps(item.event_time_utc, user)
        preferred_val = format_glucose_value(item.value, item.entered_unit, preferred_unit)
        row = [
            local_iso,
            offset_label,
            utc_iso,
            tz_name,
            f"{item.value:f}",
            item.entered_unit,
            preferred_val,
            preferred_unit,
            item.get_context_display(),
        ]
        rows.append([sanitize_csv_cell(cell) for cell in row])
    return rows


def cleanup_expired_exports(*, now: datetime | None = None) -> dict[str, int]:
    """Remove expired, over-aged, or deactivated-user exports and stale temporary files."""
    current = now or timezone.now()
    retention_cutoff = current - EXPORT_FILE_MAX_AGE

    stale_qs = GlucoseExport.objects.filter(
        models.Q(expires_at__lte=current)
        | models.Q(created_at__lte=retention_cutoff)
        | models.Q(account__is_active=False)
        | models.Q(account__is_staff=True)
        | models.Q(account__is_superuser=True)
    )
    stale_count, _ = stale_qs.delete()

    orphan_files = 0
    root = export_temp_dir()
    if root.exists():
        active_names = set(GlucoseExport.objects.values_list("file_name", flat=True))
        stale_tmp_cutoff = (current - timedelta(hours=1)).timestamp()
        for entry in root.iterdir():
            if not entry.is_file():
                continue
            if entry.suffix == ".tmp":
                try:
                    if entry.stat().st_mtime <= stale_tmp_cutoff:
                        entry.unlink(missing_ok=True)
                        orphan_files += 1
                except OSError:
                    pass
            elif entry.suffix == ".csv" and entry.name not in active_names:
                try:
                    entry.unlink(missing_ok=True)
                    orphan_files += 1
                except OSError:
                    pass

    return {"expired_records": stale_count, "orphan_files": orphan_files}


def _write_csv_atomically(file_name: str, rows: list[list[str]]) -> Path:
    root = export_temp_dir()
    root.mkdir(parents=True, exist_ok=True)
    target_path = resolve_export_file_path(file_name)
    if target_path is None:
        raise OSError("Invalid export path")

    fd, tmp_path_str = tempfile.mkstemp(prefix="export-", suffix=".tmp", dir=root)
    tmp_path = Path(tmp_path_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, delimiter=",", quotechar='"', quoting=csv.QUOTE_MINIMAL)
            writer.writerows(rows)
        os.replace(tmp_path, target_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        target_path.unlink(missing_ok=True)
        raise
    return target_path


def create_glucose_csv_export(user, *, start_date: date, end_date: date, request=None) -> tuple[dict, int]:
    """Generate a protected, time-limited UTF-8 CSV file for the authenticated owner."""
    if not is_patient_active(user):
        raise AuthenticationFailed("يرجى تسجيل الدخول.")

    now = timezone.now()
    cleanup_expired_exports(now=now)

    preferred_unit = preferred_unit_for(user)
    utc_start, utc_end = local_date_range_to_utc(start_date, end_date, user)
    measurements = list(
        BloodGlucoseMeasurement.objects.filter(
            account=user,
            event_time_utc__gte=utc_start,
            event_time_utc__lt=utc_end,
        ).order_by("event_time_utc", "id")
    )

    if not measurements:
        return (
            {
                "message": "تصدير قياسات السكر",
                "exported": False,
                "empty_state": EMPTY_EXPORT_MESSAGE,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "preferred_unit": preferred_unit,
                "record_count": 0,
                "export_id": None,
                "download_url": None,
                "file_name": None,
                "expires_at": None,
            },
            200,
        )

    if not preferred_unit:
        raise ValidationError(
            {"preferred_unit": "يرجى اختيار وحدة القياس المفضلة (mg/dL أو mmol/L) قبل تصدير البيانات."}
        )

    export_id = uuid.uuid4()
    file_name = f"{export_id}.csv"
    download_file_name = f"sugarcare-glucose-{start_date.isoformat()}-to-{end_date.isoformat()}.csv"
    expires_at = now + EXPORT_LINK_TTL

    if not is_patient_active(user):
        raise AuthenticationFailed("يرجى تسجيل الدخول.")

    export = GlucoseExport.objects.create(
        id=export_id,
        account=user,
        start_date=start_date,
        end_date=end_date,
        preferred_unit=preferred_unit,
        record_count=len(measurements),
        file_name=file_name,
        expires_at=expires_at,
    )

    try:
        rows = build_glucose_csv_rows(measurements, user=user, preferred_unit=preferred_unit)
        _write_csv_atomically(file_name, rows)
    except Exception as exc:
        remove_export_file(file_name)
        export.delete()
        logger.warning("CSV export generation failed for user_id=%s (%s)", user.pk, type(exc).__name__)
        raise ExportUnavailable() from exc

    download_path = reverse("api-exports-download", kwargs={"export_id": str(export.pk)})
    download_url = request.build_absolute_uri(download_path) if request is not None else download_path
    logger.info("CSV export generated for user_id=%s export_id=%s", user.pk, export.pk)

    return (
        {
            "message": "تم تجهيز ملف تصدير قياسات السكر.",
            "exported": True,
            "empty_state": None,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "preferred_unit": preferred_unit,
            "record_count": len(measurements),
            "export_id": str(export.pk),
            "download_url": download_url,
            "file_name": download_file_name,
            "expires_at": expires_at.isoformat().replace("+00:00", "Z"),
        },
        201,
    )


def load_export_for_download(user, *, export_id_raw: str) -> tuple[GlucoseExport, bytes, str]:
    """Recheck active ownership, expiry, and read non-empty CSV bytes for protected download."""
    if not is_patient_active(user):
        raise AuthenticationFailed("يرجى تسجيل الدخول.")

    try:
        export_uuid = uuid.UUID(str(export_id_raw))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ResourceNotFound("ملف التصدير المطلوب غير موجود.") from exc

    export = GlucoseExport.objects.filter(pk=export_uuid, account=user).first()
    if export is None:
        raise ResourceNotFound("ملف التصدير المطلوب غير موجود.")

    now = timezone.now()
    if export.expires_at <= now or export.created_at <= now - EXPORT_FILE_MAX_AGE:
        export.delete()
        raise ResourceNotFound("انتهت صلاحية رابط التصدير. يرجى إنشاء ملف تصدير جديد.")

    path = resolve_export_file_path(export.file_name)
    if path is None or not path.exists():
        export_id = export.pk
        export.delete()
        logger.warning("Temporary CSV export missing on download for user_id=%s export_id=%s", user.pk, export_id)
        raise ExportUnavailable("تعذّر العثور على ملف التصدير. يرجى إنشاء ملف جديد.")

    try:
        payload = path.read_bytes()
    except OSError as exc:
        export.delete()
        logger.warning("CSV export read failed for user_id=%s (%s)", user.pk, type(exc).__name__)
        raise ExportUnavailable("تعذّر قراءة ملف التصدير. حاول لاحقاً.") from exc

    if not payload:
        export.delete()
        raise ExportUnavailable("تعذّر قراءة ملف التصدير. يرجى إنشاء ملف جديد.")

    download_file_name = f"sugarcare-glucose-{export.start_date.isoformat()}-to-{export.end_date.isoformat()}.csv"
    logger.info("CSV export downloaded for user_id=%s export_id=%s", user.pk, export.pk)
    return export, payload, download_file_name
