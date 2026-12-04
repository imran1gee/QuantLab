from django.shortcuts import render
from brokers.alpaca_client import AlpacaBroker
from brokers.market_data import MarketData

SYMBOLS = ["AAPL", "MSFT", "NVDA", "AMZN", "TSLA"]



def webull_context():
    from brokers.webull_client import WebullBroker

    broker = WebullBroker()
    balance = broker.account_summary()

    usd = next(
        a for a in balance["account_currency_assets"]
        if a["currency"] == "USD"
    )

    return {
        "connected": True,
        "equity": balance["total_net_liquidation_value"],
        "cash": balance["total_cash_balance"],
        "buying_power": usd["buying_power"],
        "settled_cash": usd["settled_cash"],
        "day_profit_loss": balance["total_day_profit_loss"],
        "active_positions": len(broker.positions()),
    }


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def webull_positions(raw):
    """Convert Webull positions to the same shape the Alpaca page uses."""
    return [
        {
            "symbol": p.get("symbol", ""),
            "quantity": _num(p.get("quantity")),
            "entry_price": _num(p.get("cost_price")),
            "current_price": _num(p.get("last_price")),
            "market_value": _num(p.get("market_value")),
            "profit_loss": _num(p.get("unrealized_profit_loss")),
            "return_pct": _num(p.get("unrealized_profit_loss_rate")) * 100,
        }
        for p in raw
    ]


def webull_orders(raw):
    """Flatten Webull order history into the same shape as Alpaca's."""
    from datetime import datetime

    rows = []
    for group in raw:
        for o in group.get("orders", []):
            filled_qty = _num(o.get("filled_quantity"))
            filled_price = _num(o.get("filled_price"))

            submitted = None
            stamp = o.get("place_time_at")
            if stamp:
                try:
                    submitted = datetime.fromisoformat(
                        stamp.replace("Z", "+00:00")
                    )
                except ValueError:
                    submitted = None

            rows.append({
                "symbol": o.get("symbol", ""),
                "side": (o.get("side") or "").lower(),
                # Webull does not echo the dollar amount; use what filled.
                "notional": filled_qty * filled_price,
                "filled_qty": filled_qty,
                "filled_price": filled_price,
                "status": (o.get("status") or "").lower(),
                "submitted_at": submitted,
            })

    rows.sort(
        key=lambda r: r["submitted_at"].timestamp() if r["submitted_at"] else 0,
        reverse=True,
    )
    return rows


def home(request):
    context = {}

    try:
        context.update(AlpacaBroker().account_summary())
    except Exception:
        context["connected"] = False
        context["error"] = "Alpaca connection unavailable."

    try:
        context["watchlist"] = MarketData().watchlist(SYMBOLS)
    except Exception:
        context["watchlist"] = []
        context["market_error"] = "Market data unavailable."

    try:
        context["webull"] = webull_context()
    except Exception:
        context["webull"] = {"connected": False}

    return render(request, "dashboard/home.html", context)


def section(request, title):
    return render(
        request,
        "dashboard/section.html",
        {"title": title}
    )


def rankings(request):
    from strategies.momentum import MomentumStrategy

    try:
        stocks = MarketData().watchlist(SYMBOLS)
        rankings = MomentumStrategy().rank(stocks)
        context = {"rankings": rankings}
    except Exception:
        context = {"error": "Ranking data unavailable."}

    return render(
        request,
        "dashboard/rankings.html",
        context
    )


def rankings(request):
    import json
    from pathlib import Path
    from django.conf import settings

    path = Path(settings.BASE_DIR) / "data" / "rankings.json"

    stocks = json.loads(path.read_text()) if path.exists() else []

    return render(
        request,
        "dashboard/rankings.html",
        {"rankings": stocks}
    )


def portfolios(request):
    selected = request.GET.get("broker", "alpaca")

    if selected not in ("alpaca", "webull"):
        selected = "alpaca"
    if selected == "webull" and not request.user.is_superuser:
        selected = "alpaca"

    try:
        if selected == "webull":
            from brokers.webull_client import WebullBroker

            broker = WebullBroker()
            context = webull_context()
            context["positions"] = webull_positions(broker.positions())
            context["orders"] = webull_orders(broker.orders())
        else:
            broker = AlpacaBroker()
            context = broker.account_summary()
            context["positions"] = broker.positions()
            context["orders"] = broker.orders()

    except Exception:
        context = {"error": "Broker connection unavailable."}

    context["selected_broker"] = selected
    context["can_webull"] = request.user.is_superuser

    if "positions" in context:
        pl = sum(float(p.get("profit_loss") or 0) for p in context["positions"])
        cost = sum(float(p.get("market_value") or 0) - float(p.get("profit_loss") or 0)
                   for p in context["positions"])
        context["open_pl"] = pl
        context["open_pl_pct"] = 100 * pl / cost if cost > 0 else 0

    return render(
        request, "dashboard/portfolios.html", context
    )


def signals(request):
    import json
    from pathlib import Path
    from django.conf import settings
    from strategies.signals import MomentumSignals

    try:
        path = Path(settings.BASE_DIR) / "data" / "rankings.json"
        rankings = json.loads(path.read_text())

        broker = AlpacaBroker()
        positions = broker.positions()
        cash = broker.account_summary()["cash"]

        budget = min(1000, max(0, cash))

        signals = MomentumSignals().generate(
            rankings, positions, budget=budget, top_n=10
        )

        context = {
            "signals": signals,
            "budget": budget,
            "total_allocation": sum(s["allocation"] for s in signals),
            "buy_count": sum(s["action"] == "BUY" for s in signals),
            "hold_count": sum(s["action"] == "HOLD" for s in signals),
        }

    except Exception:
        context = {"error": "Unable to generate trading signals."}

    return render(request, "dashboard/signals.html", context)


def execute_trades(request):
    if not request.user.is_superuser:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("Owner only")
    import json
    from pathlib import Path
    from django.conf import settings
    from django.http import HttpResponseForbidden
    from django.views.decorators.csrf import csrf_protect
    from brokers.execution import PaperExecution
    from strategies.signals import MomentumSignals

    if request.method != "POST":
        return HttpResponseForbidden("POST required")

    if request.POST.get("confirm") != "yes":
        return HttpResponseForbidden("Confirmation required")

    try:
        path = Path(settings.BASE_DIR) / "data" / "rankings.json"
        rankings = json.loads(path.read_text())

        broker = AlpacaBroker()
        clock = broker.client.get_clock()

        if not clock.is_open:
            raise RuntimeError("Market is closed.")

        from datetime import timedelta

        today = clock.timestamp.date()
        calendar = broker.client.get_calendar(
            __import__(
                "alpaca.trading.requests",
                fromlist=["GetCalendarRequest"]
            ).GetCalendarRequest(
                start=today - timedelta(days=14),
                end=today - timedelta(days=1)
            )
        )

        latest = max(c.date for c in calendar).isoformat()

        if not rankings or any(
            s["date"] != latest for s in rankings
        ):
            raise RuntimeError(
                "Refresh rankings before execution."
            )

        positions = broker.positions()
        cash = float(broker.account_summary()["cash"])

        signals = MomentumSignals().generate(
            rankings,
            positions,
            budget=min(1000, max(0, cash)),
            top_n=10
        )

        results = PaperExecution().execute(
            signals, confirmed=True
        )

        context = {"results": results}

    except Exception as e:
        context = {"error": str(e)}

    return render(
        request,
        "dashboard/execution.html",
        context
    )


def backtesting(request):
    import json
    from pathlib import Path
    from django.conf import settings

    path = Path(settings.BASE_DIR) / "data" / "backtest_results.json"

    if not path.exists():
        context = {"error": "Run the backtesting engine first."}
    else:
        context = {"result": json.loads(path.read_text())}

    return render(request, "dashboard/backtesting.html", context)


def strategy_list(request):
    from strategies.momentum import MomentumStrategy

    return render(request, "dashboard/strategies.html", {
        "weights": MomentumStrategy().weights
    })


def broker_list(request):
    from brokers.alpaca_client import AlpacaBroker

    context = {}

    try:
        broker = AlpacaBroker()
        context["account"] = broker.account_summary()
        context["connected"] = True
    except Exception:
        context["connected"] = False

    context["show_webull"] = request.user.is_superuser

    try:
        if not request.user.is_superuser:
            raise PermissionError("owner only")
        from brokers.webull_client import WebullBroker

        webull = WebullBroker()
        balance = webull.account_summary()

        usd = next(
            a for a in balance["account_currency_assets"]
            if a["currency"] == "USD"
        )

        context["webull"] = {
            "equity": balance["total_net_liquidation_value"],
            "cash": balance["total_cash_balance"],
            "buying_power": usd["buying_power"],
            "settled_cash": usd["settled_cash"],
            "positions": len(webull.positions()),
        }

        context["webull_connected"] = True

    except Exception:
        context["webull_connected"] = False

    return render(request, "dashboard/brokers.html", context)


def manual_trade(request):
    import uuid
    from pathlib import Path
    from django.conf import settings
    from django.core import signing
    from brokers.manual_trading import ManualTrading

    context = {}

    if request.method == "POST":
        try:
            if request.POST.get("action") == "preview":

                broker_name = request.POST.get("broker", "alpaca")

                if broker_name == "webull" and not request.user.is_superuser:
                    raise ValueError("Webull is not available for your account.")

                if broker_name == "webull":
                    from brokers.webull_trading import WebullTrading
                    preview = WebullTrading().preview(request.POST)
                elif broker_name == "alpaca":
                    preview = ManualTrading().validate(request.POST)
                    preview["broker"] = "alpaca"
                else:
                    raise ValueError("Invalid broker")

                token = signing.dumps({
                    "order": preview,
                    "id": "ql-" + uuid.uuid4().hex,
                    "u": request.user.id,
                }, salt="quantlab-manual")

                context["preview"] = preview
                context["token"] = token

            elif request.POST.get("action") == "confirm":
                payload = signing.loads(
                    request.POST.get("token", ""),
                    salt="quantlab-manual",
                    max_age=300
                )

                if payload.get("u") != request.user.id:
                    raise ValueError("This order belongs to another session. Start again.")

                broker_name = payload["order"].get("broker", "alpaca")

                if broker_name == "webull" and not request.user.is_superuser:
                    raise ValueError("Webull is not available for your account.")

                if broker_name == "webull":
                    from brokers.webull_trading import WebullTrading
                    trader = WebullTrading()
                elif broker_name == "alpaca":
                    trader = ManualTrading()
                else:
                    raise ValueError("Invalid broker")

                if not AlpacaBroker().client.get_clock().is_open:
                    raise ValueError("Market is closed")

                folder = Path(settings.BASE_DIR) / "data" / "manual_orders"
                folder.mkdir(parents=True, exist_ok=True)

                lock = folder / (payload["id"] + ".lock")

                try:
                    with lock.open("x") as f:
                        f.write(payload["id"])
                except FileExistsError:
                    raise ValueError(
                        "Order already attempted. Check order history."
                    )

                try:
                    context["result"] = trader.submit(
                        payload["order"], payload["id"]
                    )
                except Exception as e:
                    import traceback; traceback.print_exc()
                    context["error"] = (
                        "Order attempt unsuccessful or uncertain. "
                        "Check the selected broker order history before retrying."
                        f" Reason: {str(e)[:300]}"
                    )

        except ValueError as e:
            context["error"] = str(e)
        except Exception:
            context["error"] = (
                "Unable to process order. Check inputs, "
                "connection and order history."
            )

    return render(request, "dashboard/manual_trade.html", context)
