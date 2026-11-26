import os
from datetime import datetime, timedelta, timezone

import pandas as pd
from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.data.enums import DataFeed
from alpaca.data.enums import Adjustment

load_dotenv()


class MarketData:

    def __init__(self):
        self.client = StockHistoricalDataClient(
            os.environ["ALPACA_API_KEY"],
            os.environ["ALPACA_SECRET_KEY"]
        )

    def historical_bars(self, symbols, days=400):
        now = datetime.now(timezone.utc)

        request = StockBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=TimeFrame.Day,
            start=now - timedelta(days=days),
            end=now,
            feed=DataFeed.IEX,
            adjustment=Adjustment.SPLIT
        )

        return self.client.get_stock_bars(request).df

    def watchlist(self, symbols):
        df = self.historical_bars(symbols)
        results = []

        for symbol, data in df.groupby(level="symbol"):
            data = data.sort_index().copy()

            if len(data) < 253:
                continue

            close = data["close"]
            previous_close = close.shift(1)

            true_range = pd.concat([
                data["high"] - data["low"],
                (data["high"] - previous_close).abs(),
                (data["low"] - previous_close).abs()
            ], axis=1).max(axis=1)

            results.append({
                "symbol": symbol,
                "price": float(close.iloc[-1]),
                "daily_return": float(
                    close.pct_change().iloc[-1] * 100
                ),
                "volume": int(data["volume"].iloc[-1]),
                "avg_volume": int(
                    data["volume"].tail(20).mean()
                ),
                "atr": float(true_range.tail(14).mean()),
                "momentum_21": float(
                    close.pct_change(21).iloc[-1] * 100
                ),
                "momentum_63": float(
                    close.pct_change(63).iloc[-1] * 100
                ),
                "momentum_126": float(
                    close.pct_change(126).iloc[-1] * 100
                ),
                "momentum_252": float(
                    close.pct_change(252).iloc[-1] * 100
                ),
                "date": data.index[-1][1].date()
            })

        return results
