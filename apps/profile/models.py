from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class DiabetesType(models.TextChoices):
    TYPE_1 = "type_1", "النوع الأول"
    TYPE_2 = "type_2", "النوع الثاني"
    GESTATIONAL = "gestational", "سكري الحمل"
    UNSPECIFIED = "unspecified", "غير محدد"


class PatientSex(models.TextChoices):
    MALE = "male", "ذكر"
    FEMALE = "female", "أنثى"


class PatientHealthProfile(models.Model):
    """Patient health profile storing only SRS-approved fields per account."""

    account = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="health_profile",
    )
    diabetes_type = models.CharField(max_length=24, choices=DiabetesType.choices)
    diagnosis_date = models.DateField()
    date_of_birth = models.DateField(null=True, blank=True)
    sex = models.CharField(max_length=16, choices=PatientSex.choices, blank=True, default="")
    height_cm = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(Decimal("999.99"))],
    )
    weight_kg = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(Decimal("999.99"))],
    )
    health_notes = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(diabetes_type__in=DiabetesType.values),
                name="profile_valid_diabetes_type",
            ),
            models.CheckConstraint(
                condition=models.Q(sex__in=["", *PatientSex.values]),
                name="profile_valid_sex",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(height_cm__isnull=True)
                    | (models.Q(height_cm__gte=Decimal("0.01")) & models.Q(height_cm__lte=Decimal("999.99")))
                ),
                name="profile_height_range",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(weight_kg__isnull=True)
                    | (models.Q(weight_kg__gte=Decimal("0.01")) & models.Q(weight_kg__lte=Decimal("999.99")))
                ),
                name="profile_weight_range",
            ),
        ]
