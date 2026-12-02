from django.core.management.base import BaseCommand, CommandError

from portfolio.sync import SyncBusy, run_sync


class Command(BaseCommand):

    help = "Fetch only the missing price bars and recompute rankings."

    def handle(self, *args, **options):
        try:
            stats = run_sync()
        except SyncBusy as e:
            raise CommandError(str(e))
        self.stdout.write(self.style.SUCCESS(stats["message"]))
