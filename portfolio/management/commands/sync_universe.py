from django.core.management.base import BaseCommand
from django.db import transaction
from portfolio.models import Security
from brokers.alpaca_client import AlpacaBroker
from alpaca.trading.requests import GetAssetsRequest
from alpaca.trading.enums import AssetClass, AssetStatus
from time import perf_counter


class Command(BaseCommand):

    help = "Synchronize the Alpaca US equity universe"

    def handle(self, *args, **options):
        start = perf_counter()

        client = AlpacaBroker().client

        assets = client.get_all_assets(
            GetAssetsRequest(
                asset_class=AssetClass.US_EQUITY,
                status=AssetStatus.ACTIVE
            )
        )

        securities = [
            Security(
                symbol=a.symbol,
                name=a.name,
                exchange=a.exchange.value,
                tradable=a.tradable,
                active=True,
                fractionable=a.fractionable,
                shortable=a.shortable
            )
            for a in assets
        ]

        with transaction.atomic():
            Security.objects.all().update(active=False)

            Security.objects.bulk_create(
                securities,
                update_conflicts=True,
                unique_fields=["symbol"],
                update_fields=[
                    "name",
                    "exchange",
                    "tradable",
                    "active",
                    "fractionable",
                    "shortable",
                    "updated_at"
                ],
                batch_size=500
            )

        self.stdout.write(
            f"Active securities: "
            f"{Security.objects.filter(active=True).count()}"
        )

        self.stdout.write(
            f"Tradable securities: "
            f"{Security.objects.filter(active=True, tradable=True).count()}"
        )

        self.stdout.write(
            f"Execution time: {perf_counter() - start:.2f} seconds"
        )
