import os
from time import perf_counter
from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockSnapshotRequest
from alpaca.data.enums import DataFeed
from portfolio.models import Security

load_dotenv()


def screen_stocks(limit=200):
    start = perf_counter()

    client = StockHistoricalDataClient(
        os.environ["ALPACA_API_KEY"],
        os.environ["ALPACA_SECRET_KEY"]
    )

    symbols = list(
        Security.objects.filter(
            active=True,
            tradable=True,
            exchange__in=["NASDAQ", "NYSE", "AMEX"]
        ).values_list("symbol", flat=True)
    )

    results = []
    failed = 0
    batch_size = 500

    for i in range(0, len(symbols), batch_size):
        batch = symbols[i:i + batch_size]

        try:
            snapshots = client.get_stock_snapshot(
                StockSnapshotRequest(
                    symbol_or_symbols=batch,
                    feed=DataFeed.IEX
                )
            )

            for symbol, snapshot in snapshots.items():
                bar = snapshot.previous_daily_bar

                if bar is None:
                    continue

                price = float(bar.close)
                volume = float(bar.volume)
                dollar_volume = price * volume

                if price >= 5 and dollar_volume >= 1000000:
                    results.append({
                        "symbol": symbol,
                        "price": price,
                        "volume": volume,
                        "dollar_volume": dollar_volume
                    })

        except Exception as e:
            failed += 1
            print("Batch failed:", type(e).__name__)

        print(
            f"Processed {min(i + batch_size, len(symbols))}"
            f"/{len(symbols)} | Eligible: {len(results)}",
            flush=True
        )

    results.sort(
        key=lambda x: x["dollar_volume"],
        reverse=True
    )

    print("Failed batches:", failed)
    print(f"Execution time: {perf_counter() - start:.2f} seconds")

    return results[:limit]
