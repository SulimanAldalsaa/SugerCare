from django.core.management.base import BaseCommand

from exports.services import cleanup_expired_exports


class Command(BaseCommand):
    help = "Remove expired temporary glucose CSV export files and metadata."

    def handle(self, *args, **options):
        summary = cleanup_expired_exports()
        self.stdout.write(str(summary))
