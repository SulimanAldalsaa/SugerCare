from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class GlucoseUnit(models.TextChoices):
    MG_DL = "mg/dL", "mg/dL"
    MMOL_L = "mmol/L", "mmol/L"


class MeasurementContext(models.TextChoices):
    FASTING = "fasting", "صائم"
    BEFORE_MEAL = "before-meal", "قبل الوجبة"
    AFTER_MEAL = "after-meal", "بعد الوجبة"


class GlucosePreference(models.Model):
    """Optional display-unit preference created only when explicitly selected by the patient."""

    account = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="glucose_preference",
    )
    preferred_unit = models.CharField(max_length=16, choices=GlucoseUnit.choices)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(preferred_unit__in=GlucoseUnit.values),
                name="glucose_valid_preferred_unit",
            ),
        ]


class BloodGlucoseMeasurement(models.Model):
    """Patient-recorded blood glucose measurement preserving original entered value/unit and UTC time."""

    account = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="glucose_measurements",
    )
    value = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(Decimal("9999.99"))],
    )
    entered_unit = models.CharField(max_length=16, choices=GlucoseUnit.choices)
    context = models.CharField(max_length=24, choices=MeasurementContext.choices)
    event_time_utc = models.DateTimeField()

    class Meta:
        ordering = ["-event_time_utc", "-id"]
        indexes = [
            models.Index(fields=["account", "-event_time_utc", "-id"], name="glucose_owner_time_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(value__gte=Decimal("0.01")) & models.Q(value__lte=Decimal("9999.99")),
                name="glucose_value_range",
            ),
            models.CheckConstraint(
                condition=models.Q(entered_unit__in=GlucoseUnit.values),
                name="glucose_valid_entered_unit",
            ),
            models.CheckConstraint(
                condition=models.Q(context__in=MeasurementContext.values),
                name="glucose_valid_context",
            ),
        ]
