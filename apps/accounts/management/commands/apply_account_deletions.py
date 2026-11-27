import json
from datetime import timedelta
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_aware

from apps.accounts.models import DeletedAccount, User


class Command(BaseCommand):
    help = "Apply the latest trusted deletion ledger to an isolated restored database."

    def add_arguments(self, parser):
        parser.add_argument("ledger", type=Path)

    @transaction.atomic
    def handle(self, *args, **options):
        with options["ledger"].open(encoding="utf-8-sig") as stream:
            entries = json.load(stream)
        if not isinstance(entries, list):
            raise CommandError("Expected a Django dumpdata JSON array.")
        for entry in entries:
            if entry["model"] != "accounts.deletedaccount":
                raise CommandError("Unexpected model in deletion ledger.")
            fields = entry["fields"]
            owner_id = fields["owner_id"]
            # Match the owner's creation instant at Django fixture precision.
            joined = parse_datetime(fields["owner_joined"])
            if not joined or not is_aware(joined):
                raise CommandError("Expected a timezone-aware creation timestamp.")
            start = joined.replace(microsecond=(joined.microsecond // 1000) * 1000)
            user = User.objects.select_for_update().filter(pk=owner_id, date_joined__gte=start, date_joined__lt=start + timedelta(milliseconds=1)).first()
            if user:
                user.delete()
            if not DeletedAccount.objects.filter(owner_id=owner_id, owner_joined__gte=start, owner_joined__lt=start + timedelta(milliseconds=1)).exists():
                DeletedAccount.objects.create(owner_id=owner_id, owner_joined=joined)

