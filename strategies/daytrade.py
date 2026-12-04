"""Day-trade experiment: buy the top-ranked stocks in the morning, sell them
shortly before the close.  Paper trading only.

Timing is flexible, not clock-exact.  tick() is called repeatedly (every
~30 s) and decides from the current time what is allowed:

    before open + 5 min ........ wait
    open+5 .. sell time - 30 ... BUY window  (start late => still buys)
    sell time - 30 .. sell time  too late to buy => day skipped
    sell time (close - 30 min).. SELL window (cancel unfilled buys, sell
                                 what was bought, retry until flat)

Everything is recorded in the database before it is sent, with
deterministic client order ids, so a restart or a repeated tick can never
buy or sell twice.  We only ever sell the quantity this strategy bought.
"""

import json
import logging
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q

from portfolio.models import DayTradeConfig, DayTradeDay, DayTradeOrder, DayTradeRequest

logger = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")

OPEN_DELAY = timedelta(minutes=5)
SELL_BEFORE_CLOSE = timedelta(minutes=30)
BUY_CUTOFF_BEFORE_SELL = timedelta(minutes=30)
MAX_SELL_ATTEMPTS = 5
MAX_MANUAL_BUY = Decimal("100")
DUST = Decimal("0.000001")

PENDING, BUYING, HOLDING, SOLD, SKIPPED, ERROR = (
    DayTradeDay.PENDING, DayTradeDay.BUYING, DayTradeDay.HOLDING,
    DayTradeDay.SOLD, DayTradeDay.SKIPPED, DayTradeDay.ERROR)
O = DayTradeOrder


def load_rankings():
    path = settings.BASE_DIR / "data" / "rankings.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return []


def has_open_day(user=None):
    """True while any of this user's days still holds (or may hold) positions."""
    return DayTradeDay.objects.filter(user=user).exclude(status__in=DayTradeDay.FINISHED).exists()


def make_cid(day_date, symbol, side, attempt=1):
    cid = f"qld-{day_date:%y%m%d}-{symbol}-{side[0]}"
    if attempt > 1:
        cid += str(attempt)
    return cid


def _set(day, status=None, message=None):
    if status:
        day.status = status
    if message is not None:
        day.message = message[:300]
    day.save()


def _apply(order, state):
    """Copy a broker order state onto our row. state: None or dict."""
    if state is None:
        return
    order.filled_qty = Decimal(str(state.get("filled_qty") or 0))
    if state.get("avg_price") is not None:
        order.avg_price = Decimal(str(state["avg_price"]))
    s = state["status"]
    if s == "filled":
        order.status = O.FILLED
    elif s == "cancelled":
        # a cancelled order with a partial fill still holds shares
        order.status = O.FILLED if order.filled_qty > 0 else O.CANCELLED
    elif s == "failed":
        order.status = O.FAILED
        order.note = (state.get("note") or "rejected by broker")[:300]
    else:
        order.status = O.SUBMITTED
    order.save()


def _sent(order, adapter):
    """Submit the order unless the broker already has it. True if now known."""
    state = adapter.get_order(order.client_order_id)
    if state is None:
        if order.side == "buy":
            adapter.buy(order.symbol, order.notional, order.client_order_id)
        else:
            adapter.sell(order.symbol, order.qty, order.client_order_id)
        order.status = O.SUBMITTED
        order.save()
        state = adapter.get_order(order.client_order_id)
    _apply(order, state)
    return state is not None


# --------------------------------------------------------------------------
# tick
# --------------------------------------------------------------------------

def tick(now, adapter, user=None, rankings_loader=load_rankings, refresh=None):
    """Advance the strategy as far as the current time allows.

    now      timezone-aware datetime
    adapter  broker adapter (see strategies/daytrade_brokers.py)
    refresh  optional callable that syncs market data (used once if stale)
    Returns a short status string.
    """
    cfg = DayTradeConfig.get(user)
    if not cfg.enabled and not has_open_day(user):
        return "disabled"

    today = now.astimezone(NY).date()

    session = adapter.session(today)
    if session is None:
        return "not a trading day"
    open_dt, close_dt = session

    mine = DayTradeDay.objects.filter(user=user)
    day = mine.filter(date=today).first()

    if now >= close_dt:
        if day and day.status not in DayTradeDay.FINISHED:
            _set(day, message="Market closed before everything was sold - will sell at the next open.")
        return "market closed"

    if now < open_dt + OPEN_DELAY:
        return "waiting for the open"

    # catch-up: an earlier day still holding shares (app was off) is sold now
    for old in mine.filter(date__lt=today).exclude(status__in=DayTradeDay.FINISHED):
        _sell_phase(old, cfg, adapter)

    if day is None and not cfg.enabled:
        return "disabled"

    if day is None:
        used = mine.exclude(status=SKIPPED).count()
        if used >= cfg.max_days:
            cfg.enabled = False
            cfg.message = f"Finished: {used} trading days done."
            cfg.save()
            return "run complete"
        day = DayTradeDay.objects.create(user=user, date=today, broker=cfg.broker)

    if day.status in DayTradeDay.FINISHED:
        return f"today {day.status}"

    sell_at = close_dt - timedelta(minutes=cfg.sell_minutes)
    cutoff = sell_at - BUY_CUTOFF_BEFORE_SELL

    _reconcile(day, adapter)
    _process_requests(day, adapter, now, sell_at)
    day.refresh_from_db()
    if day.status in DayTradeDay.FINISHED:
        return f"today {day.status}"

    if now >= sell_at or day.sell_now:
        return _sell_phase(day, cfg, adapter)
    return _buy_phase(day, cfg, adapter, now, cutoff, today, rankings_loader, refresh)


# --------------------------------------------------------------------------
# buy
# --------------------------------------------------------------------------

def _buy_phase(day, cfg, adapter, now, cutoff, today, rankings_loader, refresh):
    buys = list(day.orders.filter(side="buy"))

    if not cfg.enabled and not buys:
        _set(day, SKIPPED, "Stopped before buying.")
        return "stopped"

    if not buys:
        if now >= cutoff:
            _set(day, SKIPPED, "Too late in the day to buy - skipped.")
            return "skipped (too late)"

        need = adapter.last_completed_date(today)
        ranked = rankings_loader()
        if not ranked or str(ranked[0].get("date")) != str(need):
            if not day.refresh_tried and refresh:
                day.refresh_tried = True
                day.save()
                try:
                    refresh()
                except Exception as e:  # noqa: BLE001
                    logger.warning("refresh failed: %s", e)
                ranked = rankings_loader()
            if not ranked or str(ranked[0].get("date")) != str(need):
                have = ranked[0].get("date") if ranked else "none"
                _set(day, message=f"Rankings are stale (have {have}, need {need}). Sync market data.")
                return "waiting: stale rankings"

        picked = 0
        for item in sorted(ranked, key=lambda r: r["rank"]):
            if picked >= cfg.top_n:
                break
            sym = item["symbol"]
            cid = make_cid(today, sym, "buy")
            if len(cid) > 40 or not adapter.tradable(sym):
                continue
            DayTradeOrder.objects.create(
                day=day, symbol=sym, rank=item["rank"], side="buy",
                client_order_id=cid, notional=cfg.per_stock)
            picked += 1
        buys = list(day.orders.filter(side="buy"))
        if not buys:
            _set(day, SKIPPED, "No tradable stocks found.")
            return "skipped (nothing tradable)"

    for o in buys:
        if o.status == O.PLANNED:
            if now >= cutoff and o.rank != 0:
                o.status, o.note = O.CANCELLED, "not placed before the cutoff"
                o.save()
                continue
            try:
                _sent(o, adapter)
            except Exception as e:  # noqa: BLE001
                o.note = f"retrying: {e}"[:300]
                o.save()
                logger.warning("buy %s failed: %s", o.symbol, e)
        elif o.status == O.SUBMITTED:
            _apply(o, adapter.get_order(o.client_order_id))

    buys = list(day.orders.filter(side="buy"))
    waiting = [o for o in buys if o.status in (O.PLANNED, O.SUBMITTED)]
    filled = [o for o in buys if o.status == O.FILLED]

    if waiting:
        _set(day, BUYING, f"{len(filled)} bought, {len(waiting)} pending")
        return "buying"
    if filled:
        _set(day, HOLDING, f"Holding {len(filled)} stocks until sell time.")
        return "holding"
    _set(day, SKIPPED, "No buy orders filled.")
    return "skipped (no fills)"


# --------------------------------------------------------------------------
# sell
# --------------------------------------------------------------------------

def _remaining(day, symbol):
    bought = sum((o.filled_qty for o in day.orders.filter(symbol=symbol, side="buy")), Decimal(0))
    sold = sum((o.filled_qty for o in day.orders.filter(symbol=symbol, side="sell")), Decimal(0))
    return bought - sold


def _written_off(day, symbol):
    return day.orders.filter(symbol=symbol, side="sell", attempt__gt=MAX_SELL_ATTEMPTS).exists()


def _is_open(day, symbol):
    return _remaining(day, symbol) > DUST and not _written_off(day, symbol)


def _sell_symbol(day, b, adapter):
    """Sell what this strategy still holds of b.symbol (idempotent, retried per tick)."""
    sym = b.symbol
    if not _is_open(day, sym):
        return

    last = day.orders.filter(symbol=sym, side="sell").order_by("attempt").last()

    # an order is already out there: check on it
    if last is not None and last.status in (O.PLANNED, O.SUBMITTED):
        try:
            if last.status == O.PLANNED:
                _sent(last, adapter)
            else:
                _apply(last, adapter.get_order(last.client_order_id))
        except Exception as e:  # noqa: BLE001
            last.note = f"retrying: {e}"[:300]
            last.save()
        if last.status in (O.PLANNED, O.SUBMITTED) or not _is_open(day, sym):
            return

    attempt = (last.attempt + 1) if last else 1
    if attempt > MAX_SELL_ATTEMPTS:
        return

    qty = min(_remaining(day, sym), adapter.held_qty(sym))
    if qty <= DUST:
        # the shares are gone (sold elsewhere): stop, do not retry forever
        DayTradeOrder.objects.create(
            day=day, symbol=sym, rank=b.rank, side="sell",
            attempt=MAX_SELL_ATTEMPTS + 1, qty=0, status=O.FAILED,
            client_order_id=make_cid(day.date, sym, "sell", MAX_SELL_ATTEMPTS + 1),
            note="no shares held at the broker")
        return

    row = DayTradeOrder.objects.create(
        day=day, symbol=sym, rank=b.rank, side="sell", attempt=attempt,
        client_order_id=make_cid(day.date, sym, "sell", attempt), qty=qty)
    try:
        _sent(row, adapter)
    except Exception as e:  # noqa: BLE001
        row.note = f"retrying: {e}"[:300]
        row.save()
        logger.warning("sell %s failed: %s", sym, e)


def _sell_phase(day, cfg, adapter):
    buys = list(day.orders.filter(side="buy"))
    if not buys:
        _set(day, SKIPPED, "Nothing was bought before sell time - skipped.")
        return "skipped (no buys)"

    # stop buying: cancel anything still open, record partial fills
    for o in buys:
        if o.status == O.PLANNED:
            o.status, o.note = O.CANCELLED, "not placed"
            o.save()
        elif o.status == O.SUBMITTED:
            state = adapter.get_order(o.client_order_id)
            if state and state["status"] == "open":
                adapter.cancel(o.client_order_id)
                state = adapter.get_order(o.client_order_id)
            _apply(o, state)

    held = list(day.orders.filter(side="buy", status=O.FILLED))
    if not held:
        _set(day, SKIPPED, "No buy orders filled.")
        return "skipped (no fills)"

    seen = set()
    for b in held:
        if b.symbol not in seen:
            seen.add(b.symbol)
            _sell_symbol(day, b, adapter)

    open_syms = [b.symbol for b in held if _is_open(day, b.symbol)]
    if not open_syms:
        return _finish(day, cfg)

    dead = [s for s in open_syms
            if day.orders.filter(symbol=s, side="sell", attempt=MAX_SELL_ATTEMPTS,
                                 status__in=(O.FAILED, O.CANCELLED)).exists()]
    if dead:
        _set(day, ERROR, "Could not sell: " + ", ".join(dead) + " - sell manually at the broker.")
        return "error (sell failed)"

    _set(day, HOLDING, "Selling, still open: " + ", ".join(sorted(open_syms)))
    return "selling"


def _finish(day, cfg):
    buys = list(day.orders.filter(side="buy", status=O.FILLED))
    sells = list(day.orders.filter(side="sell", status=O.FILLED))
    values = [o.value for o in buys + sells]
    pnl = None
    written_off = day.orders.filter(side="sell", attempt__gt=MAX_SELL_ATTEMPTS).exists()
    if not written_off and all(v is not None for v in values):
        pnl = sum(o.value for o in sells) - sum(o.value for o in buys)
    day.pnl = pnl
    _set(day, SOLD, f"Sold {len(sells)} positions.")

    used = DayTradeDay.objects.filter(user=day.user).exclude(status=SKIPPED).count()
    if used >= cfg.max_days:
        cfg.enabled = False
        cfg.message = f"Finished: {used} trading days done."
        cfg.save()
    return "sold"


# --------------------------------------------------------------------------
# manual control
# --------------------------------------------------------------------------

def _reconcile(day, adapter):
    """Refresh any order we sent but have not seen filled yet."""
    for o in day.orders.filter(status=O.SUBMITTED):
        try:
            _apply(o, adapter.get_order(o.client_order_id))
        except Exception as e:  # noqa: BLE001
            logger.warning("reconcile %s: %s", o.client_order_id, e)


def _reject(r, why):
    r.status, r.note = "rejected", why[:300]
    r.save()


def _process_requests(day, adapter, now, sell_at):
    for r in day.requests.filter(status="pending").order_by("id"):
        try:
            if day.status in DayTradeDay.FINISHED:
                _reject(r, "the day is already finished")
            elif r.kind == DayTradeRequest.SELL_ALL:
                if not day.orders.filter(side="buy", status__in=(O.FILLED, O.SUBMITTED)).exists():
                    _reject(r, "nothing has been bought yet")
                else:
                    day.sell_now = True
                    day.save()
                    r.status, r.note = "done", "selling everything now"
                    r.save()
            elif r.kind == DayTradeRequest.SELL_SYMBOL:
                row = day.orders.filter(symbol=r.symbol, side="buy", status=O.FILLED).first()
                if row is None:
                    _reject(r, "not held by this strategy")
                elif not _is_open(day, r.symbol):
                    _reject(r, "already sold")
                else:
                    _sell_symbol(day, row, adapter)
                    r.status, r.note = "done", "sell sent"
                    r.save()
            elif r.kind == DayTradeRequest.BUY_MORE:
                amt = r.amount or Decimal(0)
                if day.sell_now or now >= sell_at:
                    _reject(r, "too late: selling has started")
                elif day.status not in (BUYING, HOLDING):
                    _reject(r, "no active buying day")
                elif not (Decimal(1) <= amt <= MAX_MANUAL_BUY):
                    _reject(r, f"amount must be $1 to ${MAX_MANUAL_BUY}")
                elif not adapter.tradable(r.symbol):
                    _reject(r, "not tradable / not fractionable")
                else:
                    n = day.orders.filter(symbol=r.symbol, side="buy").count() + 1
                    row = DayTradeOrder.objects.create(
                        day=day, symbol=r.symbol, rank=0, side="buy", attempt=n,
                        client_order_id=make_cid(day.date, r.symbol, "buy", n), notional=amt)
                    try:
                        _sent(row, adapter)
                    except Exception as e:  # noqa: BLE001
                        row.note = f"retrying: {e}"[:300]
                        row.save()
                    r.status, r.note = "done", "buy sent"
                    r.save()
            else:
                _reject(r, "unknown request")
        except Exception as e:  # noqa: BLE001
            logger.exception("request failed")
            _reject(r, f"error: {e}")


def live_summary(day, adapter):
    """Per-stock and total P&L for a day (realized + unrealized at current prices)."""
    syms = sorted({o.symbol for o in day.orders.filter(filled_qty__gt=0)})
    try:
        prices = adapter.prices(syms) if syms else {}
        price_error = ""
    except Exception as e:  # noqa: BLE001
        prices, price_error = {}, str(e)[:200]

    rows, total, complete = [], Decimal(0), True
    for sym in syms:
        buys = day.orders.filter(symbol=sym, side="buy", filled_qty__gt=0)
        sells = day.orders.filter(symbol=sym, side="sell", filled_qty__gt=0)
        cost = sum((o.value or 0 for o in buys), Decimal(0))
        got = sum((o.value or 0 for o in sells), Decimal(0))
        rem = _remaining(day, sym)
        px = prices.get(sym)
        holding = rem > DUST and not _written_off(day, sym)
        pnl = None
        if not holding:
            pnl = got - cost
        elif px is not None:
            pnl = got + rem * Decimal(str(px)) - cost
        if pnl is None:
            complete = False
        else:
            total += pnl
        rows.append({"symbol": sym, "qty": rem if holding else Decimal(0), "cost": cost,
                     "price": px, "pnl": pnl, "holding": holding})
    return {"rows": rows, "total": total, "complete": complete, "error": price_error}
