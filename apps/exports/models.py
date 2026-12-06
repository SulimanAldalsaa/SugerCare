import logging
import tempfile
import uuid
from pathlib import Path

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from apps.glucose.models import GlucoseUnit

logger = logging.getLogger(__name__)


def export_temp_dir() -> Path:
    """Return the root directory for temporary protected CSV export files."""
    configured = getattr(settings, "EXPORT_TEMP_DIR", None)
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / "sugarcare_exports"


def resolve_export_file_path(file_name: str) -> Path | None:
    """Resolve a stored export filename strictly inside export_temp_dir."""
    if not file_name or Path(file_name).name != file_name:
        return None
    root = export_temp_dir().resolve()
    candidate = (root / file_name).resolve()
    if candidate.parent != root:
        return None
    return candidate


def remove_export_file(file_name: str) -> None:
    """Best-effort removal of a temporary export file without exposing secrets."""
    path = resolve_export_file_path(file_name)
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Temporary export file cleanup failed (%s)", type(exc).__name__)


class GlucoseExport(models.Model):
    """Operational metadata for a protected, time-limited patient CSV export."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="glucose_exports",
    )
    start_date = models.DateField()
    end_date = models.DateField()
    preferred_unit = models.CharField(max_length=16, choices=GlucoseUnit.choices)
    record_count = models.PositiveIntegerField()
    file_name = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["account", "expires_at"], name="exports_owner_exp_idx"),
            models.Index(fields=["expires_at"], name="exports_expires_idx"),
            models.Index(fields=["created_at"], name="exports_created_idx"),
        ]


@receiver(post_delete, sender=GlucoseExport)
def delete_export_file_on_record_delete(sender, instance, **kwargs):
    """Ensure temporary CSV files are deleted whenever export metadata is removed."""
    if instance.file_name:
        remove_export_file(instance.file_name)
