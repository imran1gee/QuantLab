import os
import sys

from django.apps import AppConfig


class PortfolioConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "portfolio"

    def ready(self):
        # The server's run script sets QUANTLAB_AUTOSTART=1 so the trading loop
        # starts with the server (never during migrate/test/shell).
        if os.environ.get("QUANTLAB_AUTOSTART") != "1":
            return
        if ("runserver" in sys.argv and "--noreload" not in sys.argv
                and os.environ.get("RUN_MAIN") != "true"):
            return                                   # the reloader's parent process
        from strategies import daytrade_runner
        daytrade_runner.start_background()
