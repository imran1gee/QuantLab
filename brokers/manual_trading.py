import re
from decimal import Decimal
from alpaca.trading.requests import (
    MarketOrderRequest,
    LimitOrderRequest,
    StopOrderRequest,
    StopLimitOrderRequest,
    GetOrdersRequest,
)
from alpaca.trading.enums import (
    OrderSide,
    TimeInForce,
    QueryOrderStatus,
)
from brokers.alpaca_client import AlpacaBroker


class ManualTrading:

    def __init__(self):
        self.client = AlpacaBroker().client

    def validate(self, data):
        symbol = data.get("symbol", "").strip().upper()
        side = data.get("side")
        order_type = data.get("order_type")
        method = data.get("method")

        if not re.fullmatch(r"[A-Z0-9.-]{1,15}", symbol):
            raise ValueError("Invalid stock symbol")

        if side not in ("buy", "sell"):
            raise ValueError("Invalid order side")

        if order_type not in (
            "market", "limit", "stop", "stop_limit"
        ):
            raise ValueError("Invalid order type")

        if method not in ("dollars", "shares"):
            raise ValueError("Invalid purchase method")

        amount = Decimal(str(data.get("amount", "")))

        if not amount.is_finite() or amount <= 0:
            raise ValueError("Amount must be positive")

        if method == "dollars":
            if side != "buy" or order_type != "market":
                raise ValueError(
                    "Dollar amounts are supported only for market buys"
                )
            if amount != amount.quantize(Decimal("0.01")):
                raise ValueError("Use dollars and cents")

        asset = self.client.get_asset(symbol)

        if not asset.tradable:
            raise ValueError("Security is not tradable")

        fractional = (
            method == "dollars"
            or amount != amount.to_integral_value()
        )

        if fractional and not asset.fractionable:
            raise ValueError("Security does not support fractional orders")

        if fractional and order_type != "market":
            raise ValueError("Use whole shares for non-market orders")

        if method == "shares" and amount != amount.quantize(
            Decimal("0.000000001")
        ):
            raise ValueError("Maximum nine decimal places for shares")

        result = {
            "symbol": symbol,
            "side": side,
            "order_type": order_type,
            "method": method,
            "amount": str(amount),
        }

        for field, types in [
            ("limit_price", ("limit", "stop_limit")),
            ("stop_price", ("stop", "stop_limit")),
        ]:
            if order_type in types:
                price = Decimal(str(data.get(field, "")))

                if not price.is_finite() or price <= 0:
                    raise ValueError(f"Invalid {field}")

                result[field] = str(price)

        return result

    def submit(self, data, order_id):
        data = self.validate(data)

        if not self.client.get_clock().is_open:
            raise ValueError("Market is closed")

        account = self.client.get_account()

        if account.trading_blocked:
            raise ValueError("Account trading is blocked")

        pending = self.client.get_orders(
            filter=GetOrdersRequest(
                status=QueryOrderStatus.OPEN,
                limit=500
            )
        )

        if pending:
            raise ValueError(
                "Resolve outstanding orders before submitting another"
            )

        amount = Decimal(data["amount"])
        symbol = data["symbol"]

        if data["side"] == "sell":
            positions = {
                p.symbol: Decimal(p.qty_available or "0")
                for p in self.client.get_all_positions()
            }

            if amount > positions.get(symbol, Decimal("0")):
                raise ValueError("Insufficient available shares")

        elif data["method"] == "dollars":
            if amount > Decimal(account.cash):
                raise ValueError("Insufficient cash")

        else:
            # Restrict share-based buys to limit orders
            # so the maximum purchase cost is known.
            if data["order_type"] not in ("limit", "stop_limit"):
                raise ValueError(
                    "Use dollar-based market buys or share-based limit buys"
                )

            maximum_cost = amount * Decimal(data["limit_price"])

            if maximum_cost > Decimal(account.cash):
                raise ValueError("Insufficient cash")

        params = {
            "symbol": symbol,
            "side": OrderSide(data["side"]),
            "time_in_force": TimeInForce.DAY,
            "client_order_id": order_id,
        }

        if data["method"] == "dollars":
            params["notional"] = float(amount)
        else:
            params["qty"] = float(amount)

        classes = {
            "market": MarketOrderRequest,
            "limit": LimitOrderRequest,
            "stop": StopOrderRequest,
            "stop_limit": StopLimitOrderRequest,
        }

        for field in ("limit_price", "stop_price"):
            if field in data:
                params[field] = float(data[field])

        order = self.client.submit_order(
            classes[data["order_type"]](**params)
        )

        return {
            "symbol": order.symbol,
            "order_id": str(order.id),
            "status": order.status.value,
            "filled_qty": order.filled_qty,
        }
