import os
import json
from pathlib import Path
from decimal import Decimal

from dotenv import load_dotenv
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import (
    MarketOrderRequest,
    GetOrdersRequest
)
from alpaca.trading.enums import (
    OrderSide,
    TimeInForce,
    QueryOrderStatus
)

load_dotenv()


class PaperExecution:

    def __init__(self):
        self.client = TradingClient(
            os.environ["ALPACA_API_KEY"],
            os.environ["ALPACA_SECRET_KEY"],
            paper=True
        )

        self.lock = (
            Path(__file__).resolve().parent.parent
            / "data" / "execution.lock"
        )

    def execute(self, signals, confirmed=False):

        buys = [s for s in signals if s["action"] == "BUY"]

        amounts = [
            Decimal(str(s["allocation"])).quantize(Decimal("0.01"))
            for s in buys
        ]

        total = sum(amounts, Decimal("0"))

        if not buys:
            raise ValueError("No buy signals")

        if total > Decimal("1000"):
            raise ValueError("Budget exceeds $1,000")

        if any(a <= 0 for a in amounts):
            raise ValueError("Invalid allocation")

        symbols = [s["symbol"] for s in buys]

        if len(symbols) != len(set(symbols)):
            raise ValueError("Duplicate symbols")

        if not confirmed:
            return {
                "status": "PREVIEW",
                "orders": len(buys),
                "total": float(total),
                "paper": True,
                "already_executed": self.lock.exists()
            }

        if self.lock.exists():
            raise RuntimeError("Experiment already initiated")

        if not self.client.get_clock().is_open:
            raise RuntimeError("Market is closed")

        account = self.client.get_account()

        if account.trading_blocked:
            raise RuntimeError("Trading blocked")

        if total > Decimal(account.cash):
            raise RuntimeError("Insufficient cash")

        pending = self.client.get_orders(
            filter=GetOrdersRequest(
                status=QueryOrderStatus.OPEN,
                limit=500
            )
        )

        if pending:
            raise RuntimeError("Outstanding orders exist")

        held = {
            p.symbol for p in self.client.get_all_positions()
        }

        for symbol in symbols:
            asset = self.client.get_asset(symbol)

            if not asset.tradable or not asset.fractionable:
                raise RuntimeError(f"{symbol} is not eligible")

            if symbol in held:
                raise RuntimeError(f"{symbol} is already held")

        self.lock.parent.mkdir(parents=True, exist_ok=True)

        with self.lock.open("x") as f:
            json.dump({
                "budget": float(total),
                "symbols": symbols
            }, f)

        results = []

        for signal, amount in zip(buys, amounts):

            symbol = signal["symbol"]

            try:
                order = self.client.submit_order(
                    MarketOrderRequest(
                        symbol=symbol,
                        notional=float(amount),
                        side=OrderSide.BUY,
                        time_in_force=TimeInForce.DAY,
                        client_order_id=f"quantlab-pilot-{symbol}"
                    )
                )

                results.append({
                    "symbol": symbol,
                    "order_id": str(order.id),
                    "status": order.status.value,
                    "filled_qty": str(order.filled_qty)
                })

            except Exception as e:
                results.append({
                    "symbol": symbol,
                    "status": "RECONCILIATION_REQUIRED",
                    "error": str(e)
                })
                break

        return results
