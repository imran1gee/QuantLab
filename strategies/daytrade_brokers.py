"""Broker adapters for the day-trade engine (paper accounts only).

Every adapter provides:
    session(date)               -> (open_dt, close_dt) aware, or None
    last_completed_date(today)  -> date of the last finished trading day
    tradable(symbol)            -> bool
    buy(symbol, notional, cid)
    sell(symbol, qty, cid)
    get_order(cid)              -> None | {status: open|filled|cancelled|failed,
                                           filled_qty, avg_price, note}
    cancel(cid)
    held_qty(symbol)            -> Decimal
Market calendar and tradability always come from Alpaca (Webull has no calendar).
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def _to_dt(d, v):
    """Calendar open/close -> aware New York datetime."""
    if isinstance(v, datetime):
        if v.tzinfo is None:
            return v.replace(tzinfo=NY)
        return v.astimezone(NY)
    if isinstance(v, str):
        v = datetime.strptime(v[:5], "%H:%M").time()
    return datetime.combine(d, v, tzinfo=NY)


class AlpacaAdapter:

    def __init__(self, user=None):
        from brokers.alpaca_client import AlpacaBroker
        from brokers.context import credentials_for
        key, secret = credentials_for(user)       # the user's OWN keys
        self.client = AlpacaBroker(key, secret).client
        self._sessions = {}
        self._last_done = {}

    # ---- calendar / assets ------------------------------------------------
    def _calendar(self, start, end):
        from alpaca.trading.requests import GetCalendarRequest
        return self.client.get_calendar(GetCalendarRequest(start=start, end=end))

    def session(self, d):
        if d not in self._sessions:             # the calendar never changes within a day
            rows = self._calendar(d, d)
            self._sessions[d] = (_to_dt(d, rows[0].open), _to_dt(d, rows[0].close)) if rows else None
        return self._sessions[d]

    def last_completed_date(self, today):
        if today not in self._last_done:
            rows = self._calendar(today - timedelta(days=10), today - timedelta(days=1))
            self._last_done[today] = max(r.date for r in rows)
        return self._last_done[today]

    def tradable(self, symbol):
        try:
            a = self.client.get_asset(symbol)
        except Exception:  # noqa: BLE001
            return False
        return bool(a.tradable and a.fractionable)

    # ---- orders -----------------------------------------------------------
    def buy(self, symbol, notional, cid):
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest
        self.client.submit_order(MarketOrderRequest(
            symbol=symbol, notional=float(notional), side=OrderSide.BUY,
            time_in_force=TimeInForce.DAY, client_order_id=cid))

    def sell(self, symbol, qty, cid):
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest
        self.client.submit_order(MarketOrderRequest(
            symbol=symbol, qty=float(qty), side=OrderSide.SELL,
            time_in_force=TimeInForce.DAY, client_order_id=cid))

    def _order(self, cid):
        try:
            return self.client.get_order_by_client_id(cid)
        except Exception as e:  # noqa: BLE001
            if "40410000" in str(e) or "not found" in str(e).lower() or "404" in str(e):
                return None
            raise

    def get_order(self, cid):
        o = self._order(cid)
        if o is None:
            return None
        s = str(getattr(o.status, "value", o.status)).lower()
        if s == "filled":
            status = "filled"
        elif s in ("canceled", "cancelled", "expired", "done_for_day"):
            status = "cancelled"
        elif s in ("rejected", "suspended"):
            status = "failed"
        else:
            status = "open"
        return {"status": status,
                "filled_qty": o.filled_qty or 0,
                "avg_price": o.filled_avg_price,
                "note": s}

    def cancel(self, cid):
        o = self._order(cid)
        if o is not None:
            try:
                self.client.cancel_order_by_id(o.id)
            except Exception:  # noqa: BLE001  (already filled/cancelled)
                pass

    def prices(self, symbols):
        want = set(symbols)
        return {p.symbol: Decimal(str(p.current_price))
                for p in self.client.get_all_positions()
                if p.symbol in want and p.current_price is not None}

    def held_qty(self, symbol):
        try:
            p = self.client.get_open_position(symbol)
        except Exception:  # noqa: BLE001
            return Decimal(0)
        q = getattr(p, "qty_available", None) or p.qty
        return Decimal(str(q))


class WebullAdapter(AlpacaAdapter):
    """Webull sandbox. Calendar/tradability come from Alpaca.

    NOTE: fractional dollar-amount buys and fractional market sells have not
    been confirmed against the real Webull sandbox yet.
    """

    def __init__(self, user=None):
        from brokers.webull_client import WebullBroker
        super().__init__(user)
        self.wb = WebullBroker()

    def _place(self, symbol, side, cid, **fields):
        order = {
            "combo_type": "NORMAL",
            "client_order_id": cid,
            "symbol": symbol,
            "instrument_type": "EQUITY",
            "market": "US",
            "order_type": "MARKET",
            "support_trading_session": "CORE",
            "side": side,
            "time_in_force": "DAY",
        }
        order.update(fields)
        self.wb.parse(self.wb.client.order_v2.place_order(self.wb.account_id, [order]))

    def buy(self, symbol, notional, cid):
        self._place(symbol, "BUY", cid, entrust_type="AMOUNT",
                    total_cash_amount=str(notional))

    def sell(self, symbol, qty, cid):
        self._place(symbol, "SELL", cid, entrust_type="QTY",
                    quantity=str(qty.normalize() if hasattr(qty, "normalize") else qty))

    def get_order(self, cid):
        from brokers.webull_trading import WebullTrading
        try:
            payload = self.wb.parse(self.wb.client.order_v2.get_order_detail(
                self.wb.account_id, cid))
        except Exception:  # noqa: BLE001
            return None
        o = WebullTrading._find_order(payload, cid)
        if not o:
            return None
        s = str(o.get("status", "")).upper()
        if s == "FILLED":
            status = "filled"
        elif s == "CANCELLED":
            status = "cancelled"
        elif s == "FAILED":
            status = "failed"
        else:
            status = "open"
        return {"status": status,
                "filled_qty": o.get("filled_quantity") or 0,
                "avg_price": o.get("filled_price") or None,
                "note": s}

    def cancel(self, cid):
        try:
            self.wb.client.order_v2.cancel_order(self.wb.account_id, cid)
        except Exception:  # noqa: BLE001
            pass

    def prices(self, symbols):
        want = set(symbols)
        return {p["symbol"]: Decimal(str(p["last_price"]))
                for p in self.wb.positions()
                if p.get("symbol") in want and p.get("last_price") is not None}

    def held_qty(self, symbol):
        for p in self.wb.positions():
            if p.get("symbol") == symbol:
                return Decimal(str(p.get("quantity") or 0))
        return Decimal(0)


def get_adapter(name, user=None):
    if name == "webull":
        if user is not None and not user.is_superuser:
            raise PermissionError("Webull is not available for student accounts.")
        return WebullAdapter(user)
    return AlpacaAdapter(user)
