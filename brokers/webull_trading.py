import re
import uuid
from decimal import Decimal
from brokers.webull_client import WebullBroker


class WebullTrading:

    def __init__(self):
        self.broker = WebullBroker()

    def validate(self, data):
        symbol = data.get("symbol", "").strip().upper()
        side = data.get("side")

        if not re.fullmatch(r"[A-Z0-9.-]{1,15}", symbol):
            raise ValueError("Invalid stock symbol")

        if side not in ("buy", "sell"):
            raise ValueError("Invalid order side")

        order_type = data.get("order_type")
        method = data.get("method")

        if side != "buy":
            raise ValueError("Webull sell orders not enabled yet")

        amount = Decimal(str(data.get("amount", "")))

        if not amount.is_finite() or amount <= 0:
            raise ValueError("Invalid amount")

        result = {
            "broker": "webull",
            "symbol": symbol,
            "side": side,
            "order_type": order_type,
            "method": method,
            "amount": str(amount),
        }

        if order_type == "market" and method == "dollars":
            if amount != amount.quantize(Decimal("0.01")):
                raise ValueError("Use dollars and cents")

        elif order_type == "limit" and method == "shares":
            if amount != amount.to_integral_value():
                raise ValueError("Use whole shares")

            price = Decimal(str(data.get("limit_price", "")))

            if not price.is_finite() or price <= 0:
                raise ValueError("Invalid limit price")

            result["amount"] = str(int(amount))
            result["limit_price"] = str(price)

        else:
            raise ValueError(
                "Use dollar-based market buys or share-based limit buys"
            )

        return result

    def build_order(self, data, order_id):
        order = {
            "combo_type": "NORMAL",
            "client_order_id": order_id,
            "symbol": data["symbol"],
            "instrument_type": "EQUITY",
            "market": "US",
            "order_type": data["order_type"].upper(),
            "support_trading_session": "CORE",
            "side": data["side"].upper(),
            "time_in_force": "DAY"
        }

        if data["method"] == "dollars":
            order["entrust_type"] = "AMOUNT"
            order["total_cash_amount"] = data["amount"]
        else:
            order["entrust_type"] = "QTY"
            order["quantity"] = data["amount"]
            order["limit_price"] = data["limit_price"]

        return [order]

    def preview(self, data):
        data = self.validate(data)

        orders = self.build_order(
            data, uuid.uuid4().hex
        )

        response = self.broker.client.order_v2.preview_order(
            self.broker.account_id,
            orders
        )

        estimate = self.broker.parse(response)

        data["estimated_cost"] = estimate["estimated_cost"]
        data["estimated_fee"] = estimate["estimated_transaction_fee"]
        data["currency"] = estimate["currency"]

        return data

    def submit(self, data, order_id):
        from brokers.alpaca_client import AlpacaBroker

        data = self.validate(data)

        if data["side"] != "buy":
            raise ValueError("Webull sell orders not enabled yet")

        if not AlpacaBroker().client.get_clock().is_open:
            raise ValueError("Market is closed")

        if self.broker.open_orders():
            raise ValueError("Resolve outstanding Webull orders first")

        cost = Decimal(data["amount"])

        if data["method"] == "shares":
            cost *= Decimal(data["limit_price"])

        if cost > Decimal("1000"):
            raise ValueError("Maximum pilot order value is $1000")

        estimate = self.preview(data)

        total = max(
            cost, Decimal(estimate["estimated_cost"])
        ) + Decimal(estimate["estimated_fee"])

        balance = self.broker.account_summary()

        usd = next(
            a for a in balance["account_currency_assets"]
            if a["currency"] == "USD"
        )

        available = min(
            Decimal(usd["settled_cash"]),
            Decimal(usd["buying_power"])
        )

        if total > available:
            raise ValueError("Insufficient settled cash")

        response = self.broker.client.order_v2.place_order(
            self.broker.account_id,
            self.build_order(data, order_id)
        )

        result = self.broker.parse(response)

        return {
            "symbol": data["symbol"],
            "order_id": order_id,
            "status": "Response received — verify order history",
            "filled_qty": "Pending verification",
        }
