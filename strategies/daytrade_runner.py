"""One background loop that runs tick() for every user with an active run.

Only one loop exists per server (file lock). It starts when the server starts
(QUANTLAB_AUTOSTART=1) or when someone presses Start on the page.
"""

import logging
import threading
import time
from datetime import datetime, timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import close_old_connections

from portfolio import filelock
from portfolio.models import DayTradeConfig, DayTradeDay
from strategies.daytrade import tick
from strategies.daytrade_brokers import get_adapter

logger = logging.getLogger(__name__)

INTERVAL = 10  # seconds between rounds
LOCK_FILE = settings.BASE_DIR / "data" / ".daytrade.lock"
_thread = None


def _refresh():
    from portfolio.sync import SyncBusy, run_sync
    try:
        run_sync()
    except SyncBusy:
        pass


def active_users():
    """Users whose run is switched on, or who still hold unsold shares."""
    ids = set(DayTradeConfig.objects.filter(enabled=True, user__isnull=False)
              .values_list("user_id", flat=True))
    ids |= set(DayTradeDay.objects.filter(user__isnull=False)
               .exclude(status__in=DayTradeDay.FINISHED).values_list("user_id", flat=True))
    return list(get_user_model().objects.filter(id__in=ids, is_active=True))


def run_once(user, adapter=None):
    cfg = DayTradeConfig.get(user)
    adapter = adapter or get_adapter(cfg.broker, user)
    return tick(datetime.now(timezone.utc), adapter, user=user, refresh=_refresh)


def _round(adapters):
    for user in active_users():
        cfg = DayTradeConfig.get(user)
        key = (user.id, cfg.broker)
        try:
            if key not in adapters:
                adapters[key] = get_adapter(cfg.broker, user)
            msg = tick(datetime.now(timezone.utc), adapters[key], user=user, refresh=_refresh)
            logger.info("daytrade %s: %s", user.username, msg)
        except Exception as e:  # noqa: BLE001  (one user's problem must not stop the others)
            logger.exception("daytrade tick failed for %s", user.username)
            adapters.pop(key, None)             # rebuild the client next round
            text = f"Problem: {e}"[:300]
            if cfg.message != text:
                cfg.message = text
                cfg.save()


def run_loop():
    """Blocks forever. Returns at once if another loop already owns the lock."""
    lock = filelock.try_lock(LOCK_FILE)
    if lock is None:
        return "already running"
    adapters = {}
    try:
        while True:
            close_old_connections()
            try:
                _round(adapters)
            except Exception:  # noqa: BLE001
                logger.exception("daytrade round failed")
            time.sleep(INTERVAL)
    finally:
        filelock.unlock(lock)


def is_running():
    return filelock.is_locked(LOCK_FILE)


def start_background():
    global _thread
    if is_running():
        return False
    _thread = threading.Thread(target=run_loop, name="daytrade", daemon=True)
    _thread.start()
    return True
