import json
import pandas as pd

from pathlib import Path
from time import perf_counter
from brokers.market_data import MarketData


def download():
    start = perf_counter()

    with open("data/rankings.json") as f:
        rankings = json.load(f)

    symbols = sorted(
        {s["symbol"] for s in rankings} | {"SPY"}
    )

    market = MarketData()
    frames = []
    failed = []

    batch_size = 20

    print("Securities:", len(symbols), flush=True)

    for i in range(0, len(symbols), batch_size):

        batch = symbols[i:i + batch_size]

        try:
            df = market.historical_bars(
                batch, days=2200
            )

            if not df.empty:
                frames.append(df)

        except Exception as e:
            failed.extend(batch)
            print("Batch failed:", str(e), flush=True)

        print(
            f"Processed: "
            f"{min(i + batch_size, len(symbols))}"
            f"/{len(symbols)}",
            flush=True
        )

    if not frames:
        raise RuntimeError("No historical data downloaded")

    history = pd.concat(frames).sort_index()

    history = history[
        ~history.index.duplicated(keep="last")
    ]

    Path("data").mkdir(exist_ok=True)

    history.to_csv("data/backtest_history.csv")

    counts = history.groupby(level="symbol").size()

    print("\nDOWNLOAD SUMMARY")
    print("Requested securities:", len(symbols))
    print("Downloaded securities:", len(counts))
    print("Missing securities:",
          len(set(symbols) - set(counts.index)))
    print("Total observations:", len(history))
    print("Securities with 253+ bars:", (counts >= 253).sum())
    print("Securities with 1500+ bars:", (counts >= 1500).sum())
    print("Start:", history.index.get_level_values(1).min())
    print("End:", history.index.get_level_values(1).max())
    print("Failed batch securities:", len(failed))
    print("Execution time:",
          round(perf_counter() - start, 2), "seconds")


if __name__ == "__main__":
    download()
