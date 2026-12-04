import os
from pathlib import Path
from dotenv import load_dotenv
from alpaca.trading.client import TradingClient

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class AlpacaBroker:

    def __init__(self, api_key=None, secret_key=None):
        if api_key is None:
            from brokers.context import alpaca_credentials
            api_key, secret_key = alpaca_credentials()
        self.client = TradingClient(api_key, secret_key, paper=True)

    def account_summary(self):
        account = self.client.get_account()
        positions = self.client.get_all_positions()

        equity = float(account.equity)
        last_equity = float(account.last_equity or 0)

        daily_return = (
            100 * (equity - last_equity) / last_equity
            if last_equity > 0 else None
        )

        return {
            "equity": equity,
            "cash": float(account.cash),
            "buying_power": float(account.buying_power),
            "daily_return": daily_return,
            "active_positions": len(positions),
            "connected": True,
        }

    def positions(self):
        return [
            {
                "symbol": p.symbol,
                "quantity": float(p.qty),
                "entry_price": float(p.avg_entry_price),
                "current_price": float(p.current_price),
                "market_value": float(p.market_value),
                "profit_loss": float(p.unrealized_pl),
                "return_pct": float(p.unrealized_plpc) * 100,
            }
            for p in self.client.get_all_positions()
        ]

    def orders(self):
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus

        orders = self.client.get_orders(
            filter=GetOrdersRequest(
                status=QueryOrderStatus.ALL,
                limit=100
            )
        )

        return [
            {
                "symbol": o.symbol,
                "side": o.side.value,
                "status": o.status.value,
                "notional": o.notional,
                "quantity": o.qty,
                "filled_qty": o.filled_qty,
                "filled_price": o.filled_avg_price,
                "submitted_at": o.submitted_at,
                "client_order_id": o.client_order_id,
            }
            for o in orders
        ]
