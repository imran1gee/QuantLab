import re
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from portfolio.models import DayTradeConfig, DayTradeDay, DayTradeRequest
from strategies import daytrade_runner
from strategies.daytrade import MAX_MANUAL_BUY, has_open_day, live_summary
from strategies.daytrade_brokers import get_adapter


def _active_day(user):
    return (DayTradeDay.objects.filter(user=user)
            .exclude(status__in=DayTradeDay.FINISHED).order_by("-date").first())


def _has_keys(user):
    from accounts.models import StudentProfile
    p = StudentProfile.objects.filter(user=user).first()
    return user.is_superuser or bool(p and p.has_keys)


def daytrade(request):
    user = request.user
    cfg = DayTradeConfig.get(user)
    running = daytrade_runner.is_running()
    if (cfg.enabled or has_open_day(user)) and not running:   # resume after a restart
        daytrade_runner.start_background()
        running = True

    days = list(DayTradeDay.objects.filter(user=user).prefetch_related("orders")[:20])
    done = [d for d in days if d.status != DayTradeDay.SKIPPED]
    total = sum((d.pnl for d in done if d.pnl is not None), 0)

    active = _active_day(user)
    live = None
    if active is not None:
        try:
            live = live_summary(active, get_adapter(active.broker, user))
        except Exception as e:  # noqa: BLE001
            live = {"rows": [], "total": 0, "complete": False, "error": str(e)[:200]}

    return render(request, "dashboard/daytrade.html", {
        "cfg": cfg, "running": running, "days": days,
        "used": len(done), "total_pnl": total,
        "active": active, "live": live,
        "requests": active.requests.order_by("-id")[:8] if active else [],
        "max_buy": MAX_MANUAL_BUY,
        "has_keys": _has_keys(user),
        "can_webull": user.is_superuser,
    })


@require_POST
def daytrade_start(request):
    if not _has_keys(request.user):
        messages.error(request, "Add your Alpaca paper keys on the Account page first.")
        return redirect("daytrade")
    cfg = DayTradeConfig.get(request.user)
    broker = request.POST.get("broker")
    if broker == "alpaca" or (broker == "webull" and request.user.is_superuser):
        cfg.broker = broker
    cfg.enabled, cfg.message = True, ""
    cfg.save()
    daytrade_runner.start_background()
    return redirect("daytrade")


@require_POST
def daytrade_stop(request):
    cfg = DayTradeConfig.get(request.user)
    cfg.enabled = False
    cfg.save()
    return redirect("daytrade")


@require_POST
def daytrade_action(request):
    """Queue a manual action; the trading loop carries it out within ~10 s."""
    day = _active_day(request.user)
    if day is None:
        messages.error(request, "No active trading day right now.")
        return redirect("daytrade")

    kind = request.POST.get("kind")
    symbol = (request.POST.get("symbol") or "").strip().upper()
    amount = None

    if kind in (DayTradeRequest.BUY_MORE, DayTradeRequest.SELL_SYMBOL):
        if not re.fullmatch(r"[A-Z0-9.-]{1,15}", symbol):
            messages.error(request, "Invalid symbol.")
            return redirect("daytrade")
    elif kind == DayTradeRequest.SELL_ALL:
        symbol = ""
    else:
        messages.error(request, "Unknown action.")
        return redirect("daytrade")

    if kind == DayTradeRequest.BUY_MORE:
        try:
            amount = Decimal(request.POST.get("amount", "")).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            amount = None
        if amount is None or not (Decimal(1) <= amount <= MAX_MANUAL_BUY):
            messages.error(request, f"Amount must be $1 to ${MAX_MANUAL_BUY}.")
            return redirect("daytrade")

    DayTradeRequest.objects.create(day=day, kind=kind, symbol=symbol, amount=amount)
    daytrade_runner.start_background()
    messages.success(request, "Request queued. It runs within about 10 seconds.")
    return redirect("daytrade")


@require_POST
def daytrade_settings(request):
    """Applies to future days; today's orders are not changed."""
    cfg = DayTradeConfig.get(request.user)
    try:
        per_stock = Decimal(request.POST["per_stock"]).quantize(Decimal("0.01"))
        top_n = int(request.POST["top_n"])
        sell_minutes = int(request.POST["sell_minutes"])
    except (KeyError, InvalidOperation, ValueError):
        messages.error(request, "Invalid settings.")
        return redirect("daytrade")

    if not (Decimal(1) <= per_stock <= MAX_MANUAL_BUY and 1 <= top_n <= 20 and 5 <= sell_minutes <= 240):
        messages.error(request, "Out of range: $1-$%s per stock, 1-20 stocks, 5-240 minutes." % MAX_MANUAL_BUY)
        return redirect("daytrade")

    cfg.per_stock, cfg.top_n, cfg.sell_minutes = per_stock, top_n, sell_minutes
    cfg.save()
    messages.success(request, "Settings saved.")
    return redirect("daytrade")
