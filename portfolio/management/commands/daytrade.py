from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from portfolio.models import DayTradeConfig, DayTradeDay
from strategies import daytrade_runner


class Command(BaseCommand):
    help = ("Day-trade experiment (paper). Examples:\n"
            "  daytrade --user imran --start      enable for a user\n"
            "  daytrade --loop                    run the loop for all users\n"
            "  daytrade --user imran --status")

    def add_arguments(self, p):
        p.add_argument("--user", help="username (required for --start/--stop/--status/--once)")
        p.add_argument("--start", action="store_true")
        p.add_argument("--stop", action="store_true")
        p.add_argument("--broker", choices=["alpaca", "webull"])
        p.add_argument("--once", action="store_true", help="run one tick for the user")
        p.add_argument("--loop", action="store_true", help="run the loop for all users (blocks)")
        p.add_argument("--status", action="store_true")

    def handle(self, *a, **o):
        user = None
        if o["user"]:
            try:
                user = get_user_model().objects.get(username=o["user"])
            except get_user_model().DoesNotExist:
                raise CommandError(f"No such user: {o['user']}")

        if o["loop"]:
            self.stdout.write(str(daytrade_runner.run_loop()))
            return

        if user is None:
            raise CommandError("Pass --user NAME (or --loop).")

        cfg = DayTradeConfig.get(user)
        if o["broker"]:
            cfg.broker = o["broker"]
        if o["start"]:
            cfg.enabled, cfg.message = True, ""
        if o["stop"]:
            cfg.enabled = False
        cfg.save()

        if o["once"]:
            self.stdout.write(daytrade_runner.run_once(user))
        if o["status"] or not o["once"]:
            self.stdout.write(
                f"{user.username}: enabled={cfg.enabled} broker={cfg.broker} ${cfg.per_stock}/stock "
                f"top {cfg.top_n}, {cfg.max_days} days. {cfg.message}")
            for d in DayTradeDay.objects.filter(user=user)[:12]:
                self.stdout.write(f"  {d.date} {d.status:8} pnl={d.pnl} {d.message}")
