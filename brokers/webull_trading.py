import os
import re
import time
import uuid
from decimal import Decimal, InvalidOperation

from brokers.webull_client import WebullBroker

# Webull's names for the order types the form offers.
ORDER_TYPES = {
    "market": "MARKET",
    "limit": "LIMIT",
    "stop": "STOP_LOSS",
    "stop_limit": "STOP_LOSS_LIMIT",
}

# Webull reports positions with four decimals (e.g. 0.4132).
MAX_SHARE_DECIMALS = 4


def _plain(value):
    """Decimal -> plain string, no exponent, no trailing zeros."""
    text = format(value.normalize(), "f")
    return text


def _max_buy_usd():
    try:
        return Decimal(os.getenv("WEBULL_MAX_ORDER_USD", "1000"))
    except Exception:
        return Decimal("1000")


def _price(data, field):
    try:
        price = Decimal(str(data.get(field, "")).strip())
    except InvalidOperation:
        raise ValueError(f"Invalid {field}")

    if not price.is_finite() or price <= 0:
        raise ValueError(f"Invalid {field}")

    return price


class WebullTrading:
    """Webull sandbox trading with the same rules as ManualTrading (Alpaca)."""

    def __init__(self):
        self.broker = WebullBroker()

    # ------------------------------------------------------------------
    # validation (mirrors brokers/manual_trading.py)
    # ------------------------------------------------------------------

    def validate(self, data):
        symbol = data.get("symbol", "").strip().upper()
        side = data.get("side")
        order_type = data.get("order_type")
        method = data.get("method")

        if not re.fullmatch(r"[A-Z0-9.-]{1,15}", symbol):
            raise ValueError("Invalid stock symbol")

        if side not in ("buy", "sell"):
            raise ValueError("Invalid order side")

        if order_type not in ORDER_TYPES:
            raise ValueError("Invalid order type")

        if method not in ("dollars", "shares"):
            raise ValueError("Invalid purchase method")

        try:
            amount = Decimal(str(data.get("amount", "")).strip())
        except InvalidOperation:
            raise ValueError("Amount must be positive")

        if not amount.is_finite() or amount <= 0:
            raise ValueError("Amount must be positive")

        if method == "dollars":
            if side != "buy" or order_type != "market":
                raise ValueError(
                    "Dollar amounts are supported only for market buys"
                )
            if amount != amount.quantize(Decimal("0.01")):
                raise ValueError("Use dollars and cents")

        else:
            if side == "buy" and order_type not in ("limit", "stop_limit"):
                raise ValueError(
                    "Use dollar-based market buys or share-based limit buys"
                )

            fractional = amount != amount.to_integral_value()

            if fractional and order_type != "market":
                raise ValueError("Use whole shares for non-market orders")

            if amount != amount.quantize(
                Decimal(1).scaleb(-MAX_SHARE_DECIMALS)
            ):
                raise ValueError(
                    f"Maximum {MAX_SHARE_DECIMALS} decimal places for shares"
                )

        result = {
            "broker": "webull",
            "symbol": symbol,
            "side": side,
            "order_type": order_type,
            "method": method,
            "amount": _plain(amount),
        }

        if order_type in ("limit", "stop_limit"):
            result["limit_price"] = _plain(_price(data, "limit_price"))

        if order_type in ("stop", "stop_limit"):
            result["stop_price"] = _plain(_price(data, "stop_price"))

        return result

    # ------------------------------------------------------------------
    # order construction
    # ------------------------------------------------------------------

    def build_order(self, data, order_id):
        order = {
            "combo_type": "NORMAL",
            "client_order_id": order_id,
            "symbol": data["symbol"],
            "instrument_type": "EQUITY",
            "market": "US",
            "order_type": ORDER_TYPES[data["order_type"]],
            "support_trading_session": "CORE",
            "side": data["side"].upper(),
            "time_in_force": "DAY",
        }

        if data["method"] == "dollars":
            order["entrust_type"] = "AMOUNT"
            order["total_cash_amount"] = data["amount"]
        else:
            order["entrust_type"] = "QTY"
            order["quantity"] = data["amount"]

        if "limit_price" in data:
            order["limit_price"] = data["limit_price"]

        if "stop_price" in data:
            order["stop_price"] = data["stop_price"]

        return [order]

    # ------------------------------------------------------------------
    # preview
    # ------------------------------------------------------------------

    def preview(self, data):
        data = self.validate(data)

        orders = self.build_order(data, uuid.uuid4().hex)

        try:
            response = self.broker.client.order_v2.preview_order(
                self.broker.account_id, orders
            )
            estimate = self.broker.parse(response)

            data["estimated_cost"] = estimate["estimated_cost"]
            data["estimated_fee"] = estimate["estimated_transaction_fee"]
            data["currency"] = estimate["currency"]

        except Exception:
            # Dollar buys have a verified preview, so a failure there is
            # real. For other orders the estimate is only a convenience.
            if data["side"] == "buy" and data["method"] == "dollars":
                raise

        return data

    # ------------------------------------------------------------------
    # submit
    # ------------------------------------------------------------------

    def _market_open(self):
        from brokers.alpaca_client import AlpacaBroker

        return AlpacaBroker().client.get_clock().is_open

    def _available_shares(self, symbol):
        for p in self.broker.positions():
            if p.get("symbol") == symbol:
                return Decimal(str(p.get("quantity", "0")))
        return Decimal("0")

    def _available_cash(self):
        balance = self.broker.account_summary()

        usd = next(
            a for a in balance["account_currency_assets"]
            if a["currency"] == "USD"
        )

        return min(
            Decimal(usd["settled_cash"]),
            Decimal(usd["buying_power"]),
        )

    def submit(self, data, order_id):
        data = self.validate(data)

        if not self._market_open():
            raise ValueError("Market is closed")

        if self.broker.open_orders():
            raise ValueError("Resolve outstanding Webull orders first")

        amount = Decimal(data["amount"])
        symbol = data["symbol"]

        if data["side"] == "sell":
            if amount > self._available_shares(symbol):
                raise ValueError("Insufficient available shares")

        else:
            if data["method"] == "shares":
                cost = amount * Decimal(data["limit_price"])
            else:
                cost = amount

            if cost > _max_buy_usd():
                raise ValueError(
                    f"Maximum pilot order value is ${_max_buy_usd()}"
                )

            estimate = self.preview(dict(data))

            total = cost
            if "estimated_cost" in estimate:
                total = max(cost, Decimal(estimate["estimated_cost"]))
                total += Decimal(estimate["estimated_fee"])

            if total > self._available_cash():
                raise ValueError("Insufficient settled cash")

        self.broker.parse(
            self.broker.client.order_v2.place_order(
                self.broker.account_id,
                self.build_order(data, order_id),
            )
        )

        return self._confirm(symbol, order_id)

    # ------------------------------------------------------------------
    # what happened to the order we just placed
    # ------------------------------------------------------------------

    @staticmethod
    def _find_order(payload, order_id):
        """Pull one order dict out of whatever shape Webull returns."""
        if isinstance(payload, dict):
            if "orders" in payload and isinstance(payload["orders"], list):
                for o in payload["orders"]:
                    if o.get("client_order_id", order_id) == order_id:
                        return o
            if "status" in payload:
                return payload
        if isinstance(payload, list):
            for item in payload:
                found = WebullTrading._find_order(item, order_id)
                if found:
                    return found
        return None

    def _confirm(self, symbol, order_id, tries=4, pause=0.6):
        status, filled = None, None

        for attempt in range(tries):
            try:
                response = self.broker.client.order_v2.get_order_detail(
                    self.broker.account_id, order_id
                )
                order = self._find_order(self.broker.parse(response), order_id)

                if order:
                    status = str(order.get("status", "")).upper() or None
                    filled = order.get("filled_quantity")

                    if status in ("FILLED", "CANCELLED", "FAILED"):
                        break
            except Exception:
                pass

            if attempt < tries - 1:
                time.sleep(pause)

        if status is None:
            return {
                "symbol": symbol,
                "order_id": order_id,
                "status": "Response received — verify order history",
                "filled_qty": "Pending verification",
            }

        return {
            "symbol": symbol,
            "order_id": order_id,
            "status": status,
            "filled_qty": filled if filled is not None else "0",
        }
