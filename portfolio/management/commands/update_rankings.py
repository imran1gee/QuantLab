import json
from pathlib import Path
from time import perf_counter

from django.core.management.base import BaseCommand
from django.conf import settings
from brokers.screener import screen_stocks
from brokers.market_data import MarketData
from strategies.momentum import MomentumStrategy


class Command(BaseCommand):

    help = "Screen securities and update momentum rankings"

    def handle(self, *args, **options):
        start = perf_counter()

        selected = screen_stocks(200)
        symbols = [s["symbol"] for s in selected]

        market = MarketData()
        results = []
        failed = 0

        for i in range(0, len(symbols), 25):
            batch = symbols[i:i + 25]

            try:
                results.extend(market.watchlist(batch))
            except Exception as e:
                failed += 1
                print("Batch failed:", type(e).__name__)

            print(
                f"Processed {min(i+25, len(symbols))}"
                f"/{len(symbols)} | Valid: {len(results)}",
                flush=True
            )

        rankings = MomentumStrategy().rank(results)

        if failed or not rankings:
            raise RuntimeError(
                "Incomplete update. Previous rankings preserved."
            )

        path = Path(settings.BASE_DIR) / "data" / "rankings.json"
        temporary = path.with_suffix(".tmp")

        temporary.write_text(
            json.dumps(rankings, default=str, indent=2)
        )
        temporary.replace(path)

        print("\nTop 10 momentum securities:")

        for stock in rankings[:10]:
            print(
                stock["rank"],
                stock["symbol"],
                round(stock["momentum_score"], 2)
            )

        print("\nTotal ranked:", len(rankings))
        print(f"Execution time: {perf_counter()-start:.2f} seconds")
