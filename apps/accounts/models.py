import hashlib
import hmac
import logging
import secrets
from datetime import timedelta
from smtplib import SMTPException

from django.conf import settings
from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables


logger = logging.getLogger(__name__)


def digest(value):
    return hmac.new(settings.ACCOUNT_SIGNING_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def reset_key(user_id):
    return f"accounts:reset:{user_id}"


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("البريد الإلكتروني مطلوب")

        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        for field in ("is_staff", "is_superuser", "is_active"):
            extra_fields.setdefault(field, True)
            if extra_fields[field] is not True:
                raise ValueError(f"{field} must be True")

        return self.create_user(email, password, **extra_fields)


class User(AbstractUser):
    username = None
    email = models.EmailField(unique=True)
    is_active = models.BooleanField(default=False)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()
    time_zone = models.CharField(max_length=64, blank=True)
    pending_registration = models.BooleanField(default=False)
    failed_logins = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("email"), name="accounts_email_case_unique")]


class VerificationCode(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="challenges")
    purpose = models.CharField(max_length=12)
    target = models.EmailField()
    digest = models.CharField(max_length=128)
    issued = models.DateTimeField(auto_now_add=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        indexes = [
            models.Index(fields=["user", "purpose"]),
            models.Index(fields=["issued"]),
        ]

    @classmethod
    @sensitive_variables("code")
    def issue_code(cls, user, purpose, target):
        """Caller holds the user's row lock through issuance and delivery."""
        now = timezone.now()
        recent = user.challenges.filter(issued__gt=now - timedelta(hours=1))
        if recent.count() >= 5 or recent.filter(issued__gt=now - timedelta(seconds=60)).exists():
            return None
        # A failed dispatch consumes issuance quota but cannot supersede a valid code.
        attempt = cls.objects.create(user=user, target=target, purpose="dispatch", digest="")
        code = f"{secrets.randbelow(1000000):06d}"
        labels = {"register": "تفعيل الحساب", "recover": "استرجاع الحساب", "email": "تغيير البريد", "delete": "حذف الحساب"}
        try:
            delivered = send_mail(f"SugarCare | {labels[purpose]}", f"رمز {labels[purpose]} هو {code}. تنتهي صلاحيته بعد عشر دقائق.", None, [target])
        except (OSError, SMTPException) as exc:
            logger.warning("Email delivery failed (%s): %s, SMTP status %s", purpose, type(exc).__name__, getattr(exc, "smtp_code", None))
            return False
        if not delivered:
            logger.warning("Email backend accepted zero messages (%s)", purpose)
            return False
        user.challenges.filter(purpose=purpose).update(digest="")
        if purpose == "recover":
            cache.delete(reset_key(user.pk))
        attempt.purpose = purpose
        attempt.digest = digest(code)
        attempt.save(update_fields=["purpose", "digest"])
        return True

    @classmethod
    @sensitive_variables("code")
    def consume_code(cls, user, purpose, code, *, target=None):
        if not isinstance(code, str) or not code:
            return None
        verification_code = cls.objects.filter(user=user, purpose=purpose).order_by("-pk").first() if user else None
        if not verification_code or not verification_code.digest or verification_code.attempts >= 5 or verification_code.issued <= timezone.now() - timedelta(minutes=10):
            return None
        if target is not None and verification_code.target != target:
            return None
        if not secrets.compare_digest(verification_code.digest, digest(code)):
            verification_code.attempts += 1
            verification_code.save(update_fields=["attempts"])
            return None
        verification_code.digest = ""
        verification_code.save(update_fields=["digest"])
        return verification_code


def is_patient_active(user):
    return user is not None and user.is_active and not user.is_staff and not user.is_superuser


class AccountPasswordValidator:
    """Enforce mixed character classes and a 1024-char upper bound via AUTH_PASSWORD_VALIDATORS."""

    def validate(self, password, user=None):
        if (
            len(password) > 1024
            or not any(c.isupper() for c in password)
            or not any(c.islower() for c in password)
            or not any(c.isdigit() for c in password)
            or not any(not (c.isalnum() or c.isspace()) for c in password)
        ):
            raise ValidationError("كلمة المرور لا تستوفي الشروط.", code="password_complexity")

    def get_help_text(self):
        return "يجب أن تحتوي كلمة المرور على حرف كبير وصغير ورقم ورمز خاص (حتى 1024 محرفاً)."
