from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from portfolio.models import DayTradeConfig, DayTradeDay


class Command(BaseCommand):
    help = "Give day-trade records made before accounts existed to a user: claim_legacy --user NAME"

    def add_arguments(self, p):
        p.add_argument("--user", required=True)

    def handle(self, *a, **o):
        try:
            user = get_user_model().objects.get(username=o["user"])
        except get_user_model().DoesNotExist:
            raise CommandError(f"No such user: {o['user']}")
        days = DayTradeDay.objects.filter(user__isnull=True).update(user=user)
        cfg = DayTradeConfig.objects.filter(user__isnull=True).first()
        if cfg and not DayTradeConfig.objects.filter(user=user).exists():
            cfg.user = user
            cfg.save()
        self.stdout.write(f"Assigned {days} old day(s) to {user.username}.")
