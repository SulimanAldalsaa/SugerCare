from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.models import User


class Command(BaseCommand):
    help = "Purge expired, unverified registrations and associated temporary data."

    def handle(self, *args, **options):
        _, counts = User.objects.filter(pending_registration=True, is_active=False, date_joined__lte=timezone.now()-timedelta(days=7)).delete()
        self.stdout.write(str(counts.get("accounts.User", 0)))

