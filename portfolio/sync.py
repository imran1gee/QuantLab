"""Price synchronisation: fetch only what is missing, merge into PriceBar.

What one sync does
------------------
1. Ask Alpaca for the market clock and trading calendar.
2. For every tracked symbol work out what is missing:
     * completed trading days without a final bar (gap at the end AND holes
       in the middle), skipping days already recorded as "no data";
     * today's live bar, if the market has opened and the day is not final.
3. Download only that (symbols with the same start date share requests).
4. Split check: the download re-requests a few already-stored days. If a
   symbol's closes differ from what is stored, it was restated by a split,
   so that one symbol is re-downloaded in full and replaced.
5. Upsert. Final rows are never modified; non-final (live) rows are
   overwritten; completed days are stored as final.
6. Recompute momentum rankings from the table.

Nothing is ever trimmed. Only a split replaces a symbol's own history.
"""
import fcntl
import json
import logging
import threading
import time
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone as dt_tz
from zoneinfo import ZoneInfo

import pandas as pd
from django.conf import settings
from django.db import connection, transaction
from django.db.models import Max
from django.utils import timezone

from portfolio.models import MissingDay, PriceBar, SyncState

logger = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")

FULL_DAYS = 2200                         # history for a symbol with no rows (~6 years)
OVERLAP_DAYS = 5                         # already-stored days re-requested for the split check
BATCH_SIZE = 20
RETRIES = 3
SPLIT_TOLERANCE = 0.005                  # 0.5% close mismatch => restated
FINALIZE_DELAY = timedelta(minutes=30)   # wait after the close before freezing a day
NODATA_AGE_DAYS = 5                      # only record "no data" for days older than this
MIN_BARS = 253                           # momentum needs a 252-day return

DATA_DIR = settings.BASE_DIR / "data"
LOCK_FILE = DATA_DIR / ".sync.lock"

sleep = time.sleep  # replaceable in tests


class SyncBusy(Exception):
    pass


# --------------------------------------------------------------------------
# Alpaca access (imports are lazy so the module loads without alpaca-py)
# --------------------------------------------------------------------------

def _as_time(v):
    if isinstance(v, datetime):
        return v.time()
    if isinstance(v, str):
        return datetime.strptime(v[:5], "%H:%M").time()
    return v


class AlpacaSource:

    def __init__(self):
        from brokers.alpaca_client import AlpacaBroker
        from brokers.market_data import MarketData

        self.trading = AlpacaBroker().client
        self.data = MarketData().client

    def clock(self):
        c = self.trading.get_clock()
        return c.timestamp, bool(c.is_open)

    def calendar(self, start, end):
        from alpaca.trading.requests import GetCalendarRequest

        rows = self.trading.get_calendar(GetCalendarRequest(start=start, end=end))
        return [(r.date, _as_time(r.open), _as_time(r.close)) for r in rows]

    def bars(self, symbols, start, end):
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        request = StockBarsRequest(
            symbol_or_symbols=list(symbols),
            timeframe=TimeFrame.Day,
            start=start,
            end=end,
            feed=DataFeed.IEX,
            adjustment=Adjustment.SPLIT,
        )
        return self.data.get_stock_bars(request).df


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def tracked_symbols():
    """Symbols to keep in sync: those currently ranked, plus SPY.

    (Part B, the once-a-day stock list, will replace this source.)
    """
    path = DATA_DIR / "rankings.json"
    symbols = set()
    if path.exists():
        symbols = {s["symbol"] for s in json.loads(path.read_text())}
    if not symbols:
        latest = PriceBar.objects.aggregate(m=Max("date"))["m"]
        if latest:
            symbols = set(
                PriceBar.objects.filter(date__gte=latest - timedelta(days=30))
                .values_list("symbol", flat=True).distinct()
            )
    symbols.add("SPY")
    return sorted(symbols)


def _set_state(**fields):
    SyncState.get()
    SyncState.objects.filter(pk=1).update(**fields)


def _to_utc(d):
    return datetime.combine(d, dtime.min, tzinfo=dt_tz.utc)


def _clean(v):
    return None if pd.isna(v) else v


def _frame(df):
    """Normalise a bars frame to columns incl. symbol, date (New York date)."""
    if df is None or len(df) == 0:
        return pd.DataFrame()
    df = df.reset_index()
    df["date"] = (
        pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(NY).dt.date
    )
    ok = df[["open", "high", "low", "close"]].notna().all(axis=1) & (df["close"] > 0)
    return df[ok]


def _fetch(source, symbols, start_date, end_dt):
    """Download with retry. Returns (frame, error)."""
    error = None
    for attempt in range(RETRIES):
        try:
            return _frame(source.bars(symbols, _to_utc(start_date), end_dt)), None
        except Exception as e:  # network, rate limit, bad symbol...
            error = e
            logger.warning("fetch attempt %d failed: %s", attempt + 1, e)
            if attempt < RETRIES - 1:
                sleep(2 ** (attempt + 1))
    return None, error


def _make_obj(symbol, r, final):
    tc, vw = _clean(r.trade_count), _clean(r.vwap)
    return PriceBar(
        symbol=symbol,
        date=r.date,
        open=float(r.open),
        high=float(r.high),
        low=float(r.low),
        close=float(r.close),
        volume=int(r.volume),
        trade_count=int(tc) if tc is not None else None,
        vwap=float(vw) if vw is not None else None,
        is_final=final,
    )


def _load_stored(symbols):
    stored = {}
    for sym, d, fin in PriceBar.objects.filter(symbol__in=symbols).values_list(
        "symbol", "date", "is_final"
    ).iterator(chunk_size=50000):
        s = stored.setdefault(sym, {"first": d, "final": set()})
        if d < s["first"]:
            s["first"] = d
        if fin:
            s["final"].add(d)
    return stored


def _load_nodata(symbols):
    out = defaultdict(set)
    for sym, d in MissingDay.objects.filter(symbol__in=symbols).values_list(
        "symbol", "date"
    ):
        out[sym].add(d)
    return out


# --------------------------------------------------------------------------
# Rankings from the table
# --------------------------------------------------------------------------

def compute_rankings(symbols, include_live):
    from strategies.momentum import MomentumStrategy

    latest = PriceBar.objects.aggregate(m=Max("date"))["m"]
    if latest is None:
        return []

    qs = PriceBar.objects.filter(
        symbol__in=[s for s in symbols if s != "SPY"],
        date__gte=latest - timedelta(days=500),
    )
    if not include_live:
        qs = qs.filter(is_final=True)

    df = pd.DataFrame(
        list(qs.order_by("symbol", "date").values(
            "symbol", "date", "high", "low", "close", "volume"))
    )
    if df.empty:
        return []

    results = []
    for symbol, d in df.groupby("symbol"):
        d = d.sort_values("date").reset_index(drop=True)
        if len(d) < MIN_BARS:
            continue

        close = d["close"]
        prev = close.shift(1)
        true_range = pd.concat([
            d["high"] - d["low"],
            (d["high"] - prev).abs(),
            (d["low"] - prev).abs(),
        ], axis=1).max(axis=1)

        results.append({
            "symbol": symbol,
            "price": float(close.iloc[-1]),
            "daily_return": float(close.pct_change().iloc[-1] * 100),
            "volume": int(d["volume"].iloc[-1]),
            "avg_volume": int(d["volume"].tail(20).mean()),
            "atr": float(true_range.tail(14).mean()),
            "momentum_21": float(close.pct_change(21).iloc[-1] * 100),
            "momentum_63": float(close.pct_change(63).iloc[-1] * 100),
            "momentum_126": float(close.pct_change(126).iloc[-1] * 100),
            "momentum_252": float(close.pct_change(252).iloc[-1] * 100),
            "date": d["date"].iloc[-1].isoformat(),
        })

    return MomentumStrategy().rank(results)


def _write_json(name, payload):
    DATA_DIR.mkdir(exist_ok=True)
    path = DATA_DIR / name
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, default=str, indent=2))
    tmp.replace(path)


def write_rankings(symbols):
    """rankings.json      = completed days only (what signals/execution use,
                            and what execute_trades' freshness check expects)
       rankings_live.json = includes today's partial bar (shown on the page)
    """
    final = compute_rankings(symbols, include_live=False)
    live = compute_rankings(symbols, include_live=True)
    if final:
        _write_json("rankings.json", final)
    if live:
        _write_json("rankings_live.json", live)
    return len(final), len(live)


# --------------------------------------------------------------------------
# The sync
# --------------------------------------------------------------------------

def run_sync(source=None):
    DATA_DIR.mkdir(exist_ok=True)
    lock = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise SyncBusy("Another sync is already running.")

    try:
        return _run_sync(source or AlpacaSource())
    except SyncBusy:
        raise
    except Exception as e:
        logger.exception("sync failed")
        _set_state(status=SyncState.ERROR, message=f"Sync failed: {e}")
        raise
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def _run_sync(source):
    symbols = tracked_symbols()
    _set_state(status=SyncState.RUNNING, progress_done=0,
               progress_total=len(symbols), message="Checking market calendar")

    # ---- market state ------------------------------------------------
    now, is_open = source.clock()
    now_ny = now.astimezone(NY)
    today = now_ny.date()

    stored = _load_stored(symbols)
    nodata = _load_nodata(symbols)

    firsts = [v["first"] for v in stored.values()]
    cal_start = min(firsts) if firsts else today - timedelta(days=FULL_DAYS)
    cal = source.calendar(cal_start, today)
    cal_days = sorted(d for d, _, _ in cal)
    today_hours = next(((o, c) for d, o, c in cal if d == today), None)

    opened = bool(today_hours) and now_ny.time() >= today_hours[0]
    finalized_today = bool(today_hours) and (
        now_ny >= datetime.combine(today, today_hours[1], tzinfo=NY) + FINALIZE_DELAY
    )
    live_needed = opened and not finalized_today
    last_completed = today if finalized_today else max(
        (d for d in cal_days if d < today), default=None)
    completed = [d for d in cal_days if last_completed and d <= last_completed]

    # ---- what is missing, per symbol ------------------------------------
    plan = {}
    for sym in symbols:
        info = stored.get(sym)
        if info is None:
            plan[sym] = {"start": today - timedelta(days=FULL_DAYS),
                         "missing": set(), "check": False}
            continue
        skip = nodata.get(sym, set())
        missing = {d for d in completed
                   if d >= info["first"] and d not in info["final"] and d not in skip}
        if not missing and not live_needed:
            continue
        anchor = min(missing | ({today} if live_needed else set()))
        plan[sym] = {"start": anchor - timedelta(days=OVERLAP_DAYS),
                     "missing": missing, "check": True}

    stats = {"created": 0, "updated": 0, "restated": [], "failed": [],
             "nodata": 0, "up_to_date": len(symbols) - len(plan)}
    done = stats["up_to_date"]
    _set_state(progress_done=done, message="Fetching prices")

    def is_final_date(d):
        return d < today or (d == today and finalized_today)

    # symbols sharing a start date share requests
    groups = defaultdict(list)
    for sym, p in plan.items():
        groups[p["start"]].append(sym)

    for start, members in sorted(groups.items()):
        for i in range(0, len(members), BATCH_SIZE):
            batch = members[i:i + BATCH_SIZE]
            frame, error = _fetch(source, batch, start, now)

            if frame is None:
                stats["failed"].extend(batch)
            else:
                _process_batch(source, batch, start, frame, plan, now,
                               is_final_date, today, stats)

            done += len(batch)
            _set_state(progress_done=done)

    # ---- rankings -----------------------------------------------------
    _set_state(message="Computing rankings")
    n_final, n_live = write_rankings(symbols)

    # ---- finish ---------------------------------------------------------
    if is_open:
        market = "market open, today's bar is partial"
    elif last_completed:
        market = f"market closed, data as of {last_completed:%b %d}"
    else:
        market = "market closed"

    msg = (f"{len(symbols)} symbols | {stats['created']} new bars, "
           f"{stats['updated']} live bars refreshed | {market}")
    if stats["restated"]:
        msg += f" | split-restated: {', '.join(sorted(stats['restated']))}"
    if stats["failed"]:
        msg += (f" | {len(stats['failed'])} symbols failed "
                f"({', '.join(sorted(stats['failed'])[:8])})")

    _set_state(status=SyncState.IDLE, last_click_sync=timezone.now(),
               progress_done=len(symbols), message=msg)
    stats["message"] = msg
    stats["rankings"] = (n_final, n_live)
    return stats


def _process_batch(source, batch, start, frame, plan, now, is_final_date,
                   today, stats):
    # stored final closes in the window, for the split check
    old_close = {}
    for sym, d, c in PriceBar.objects.filter(
        symbol__in=batch, date__gte=start, is_final=True
    ).values_list("symbol", "date", "close"):
        old_close[(sym, d)] = c

    existing = {}
    for pk, sym, d, fin in PriceBar.objects.filter(
        symbol__in=batch, date__gte=start
    ).values_list("id", "symbol", "date", "is_final"):
        existing[(sym, d)] = (pk, fin)

    by_symbol = {s: g for s, g in frame.groupby("symbol")} if len(frame) else {}

    for sym in batch:
        p = plan[sym]
        g = by_symbol.get(sym)

        # --- split / restatement check ---------------------------------
        if p["check"] and g is not None:
            bad = any(
                (sym, r.date) in old_close
                and abs(r.close / old_close[(sym, r.date)] - 1) > SPLIT_TOLERANCE
                for r in g.itertuples(index=False)
            )
            if bad:
                if _replace_history(source, sym, now, is_final_date, stats):
                    stats["restated"].append(sym)
                else:
                    stats["failed"].append(sym)
                continue

        got = set()
        creates, updates = [], []
        if g is not None:
            for r in g.itertuples(index=False):
                got.add(r.date)
                final = is_final_date(r.date)
                key = (sym, r.date)
                if key not in existing:
                    creates.append(_make_obj(sym, r, final))
                elif not existing[key][1]:          # non-final: overwrite
                    obj = _make_obj(sym, r, final)
                    obj.pk = existing[key][0]
                    obj.updated_at = timezone.now()
                    updates.append(obj)
                # existing final row: never touched

        # completed days the source simply does not have -> remember them
        gone = [
            MissingDay(symbol=sym, date=d)
            for d in p["missing"]
            if d not in got and (today - d).days > NODATA_AGE_DAYS
        ]

        with transaction.atomic():
            if creates:
                PriceBar.objects.bulk_create(creates, ignore_conflicts=True)
            if updates:
                PriceBar.objects.bulk_update(
                    updates,
                    ["open", "high", "low", "close", "volume", "trade_count",
                     "vwap", "is_final", "updated_at"],
                    batch_size=500)
            if gone:
                MissingDay.objects.bulk_create(gone, ignore_conflicts=True)

        stats["created"] += len(creates)
        stats["updated"] += len(updates)
        stats["nodata"] += len(gone)


def _replace_history(source, sym, now, is_final_date, stats):
    """A split restated this symbol: re-download from its first stored day
    and replace its rows. Aborts (changing nothing) if the download fails."""
    first = PriceBar.objects.filter(symbol=sym).order_by("date").values_list(
        "date", flat=True).first()
    frame, error = _fetch(source, [sym], first, now)
    if frame is None or len(frame) == 0:
        return False

    objs = [_make_obj(sym, r, is_final_date(r.date))
            for r in frame.itertuples(index=False)]
    with transaction.atomic():
        PriceBar.objects.filter(symbol=sym).delete()
        MissingDay.objects.filter(symbol=sym).delete()
        PriceBar.objects.bulk_create(objs, ignore_conflicts=True)
    stats["created"] += len(objs)
    return True


# --------------------------------------------------------------------------
# Background thread + status, used by the dashboard button
# --------------------------------------------------------------------------

_thread_lock = threading.Lock()
_thread = None


def is_running():
    return _thread is not None and _thread.is_alive()


def _lock_is_free():
    DATA_DIR.mkdir(exist_ok=True)
    f = open(LOCK_FILE, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(f, fcntl.LOCK_UN)
        return True
    except BlockingIOError:
        return False
    finally:
        f.close()


def _worker():
    try:
        run_sync()
    except SyncBusy:
        _set_state(status=SyncState.IDLE, message="Another sync is already running.")
    except Exception:
        pass  # run_sync already stored the error message
    finally:
        connection.close()


def start_sync():
    """Start a background sync. Returns False if one is already running."""
    global _thread
    with _thread_lock:
        if is_running() or not _lock_is_free():
            return False
        _set_state(status=SyncState.RUNNING, progress_done=0,
                   message="Starting")
        _thread = threading.Thread(target=_worker, daemon=True)
        _thread.start()
        return True


def status_dict():
    s = SyncState.get()
    status, message = s.status, s.message
    if status == SyncState.RUNNING and not is_running() and _lock_is_free():
        status, message = SyncState.ERROR, "The last sync was interrupted."
    return {
        "status": status,
        "done": s.progress_done,
        "total": s.progress_total,
        "message": message,
        "last_sync": s.last_click_sync.isoformat() if s.last_click_sync else None,
    }
