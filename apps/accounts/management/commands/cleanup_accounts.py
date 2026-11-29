from datetime import timedelta

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.models import User, VerificationCode


class Command(BaseCommand):
    help = "Purge expired pending accounts, old OTP rows, and expired JWT blacklist tokens."

    def handle(self, *args, **options):
        now = timezone.now()

        _, pending_counts = User.objects.filter(
            pending_registration=True,
            is_active=False,
            date_joined__lte=now - timedelta(days=7),
        ).delete()

        _, otp_counts = VerificationCode.objects.filter(issued__lte=now - timedelta(days=1)).delete()

        call_command("flushexpiredtokens")

        summary = {
            "pending_users": pending_counts.get("accounts.User", 0),
            "verification_codes": otp_counts.get("accounts.VerificationCode", 0),
        }
        self.stdout.write(str(summary))
