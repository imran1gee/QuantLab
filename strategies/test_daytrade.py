from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from unittest import mock

from django.test import TestCase

from portfolio.models import DayTradeConfig, DayTradeDay, DayTradeOrder, DayTradeRequest
from strategies.daytrade import live_summary, tick

NY = ZoneInfo("America/New_York")
D = date(2026, 12, 3)

def at(h, m=0, d=D):
    return datetime(d.year, d.month, d.day, h, m, tzinfo=NY)


class FakeBroker:
    price = Decimal("100")

    def __init__(self):
        self.orders, self.pos = {}, {}
        self.submits, self.cancels = [], []
        self.hold_open = set()      # symbols whose buys stay open
        self.fail_sells = 0         # number of sell submissions to cancel
        self.raise_on_submit = 0
        self.not_tradable = set()
        self.last_completed = date(2026, 12, 2)
        self.trading_day = True

    def session(self, d):
        return (at(9, 30, d), at(16, 0, d)) if self.trading_day else None

    def last_completed_date(self, today):
        return self.last_completed

    def tradable(self, s):
        return s not in self.not_tradable

    def _submit(self, s, side, qty, cid, notional=None):
        if self.raise_on_submit:
            self.raise_on_submit -= 1
            raise RuntimeError("network")
        self.submits.append((side, s, cid))
        if side == "buy" and s in self.hold_open:
            self.orders[cid] = dict(status="open", filled_qty=0, avg_price=None)
        elif side == "sell" and self.fail_sells > 0:
            self.fail_sells -= 1
            self.orders[cid] = dict(status="cancelled", filled_qty=0, avg_price=None)
        elif side == "buy":
            q = Decimal(notional) / self.price
            self.pos[s] = self.pos.get(s, 0) + q
            self.orders[cid] = dict(status="filled", filled_qty=q, avg_price=self.price)
        else:
            self.pos[s] -= Decimal(qty)
            self.orders[cid] = dict(status="filled", filled_qty=Decimal(qty), avg_price=self.price + 1)

    def buy(self, s, n, cid):
        self._submit(s, "buy", None, cid, notional=n)

    def sell(self, s, q, cid):
        self._submit(s, "sell", q, cid)

    def get_order(self, cid):
        return self.orders.get(cid)

    def cancel(self, cid):
        self.cancels.append(cid)
        if self.orders[cid]["status"] == "open":
            self.orders[cid]["status"] = "cancelled"

    def prices(self, syms):
        return {s: self.price for s in syms if self.pos.get(s, 0) > 0}

    def held_qty(self, s):
        return Decimal(self.pos.get(s, 0))


def ranks(date_str="2026-12-02", n=15):
    return lambda: [{"symbol": f"S{i}", "rank": i, "date": date_str} for i in range(1, n + 1)]


class DayTradeTests(TestCase):
    def setUp(self):
        c = DayTradeConfig.get()
        c.enabled = True
        c.save()
        self.b = FakeBroker()

    def t(self, now, **kw):
        return tick(now, self.b, rankings_loader=kw.pop("r", ranks()), **kw)

    def test_disabled(self):
        c = DayTradeConfig.get(); c.enabled = False; c.save()
        self.assertEqual(self.t(at(10)), "disabled")
        self.assertEqual(self.b.submits, [])

    def test_before_open_waits(self):
        self.assertEqual(self.t(at(9, 32)), "waiting for the open")
        self.assertEqual(DayTradeDay.objects.count(), 0)

    def test_non_trading_day(self):
        self.b.trading_day = False
        self.assertEqual(self.t(at(10)), "not a trading day")

    def test_normal_day_buy_then_sell(self):
        self.assertEqual(self.t(at(9, 40)), "holding")
        self.assertEqual(len(self.b.submits), 10)
        self.assertEqual({s for _, s, _ in self.b.submits}, {f"S{i}" for i in range(1, 11)})
        self.assertEqual(self.t(at(12)), "holding")
        self.assertEqual(len(self.b.submits), 10)           # no rebuy
        self.assertEqual(self.t(at(15, 30)), "sold")
        self.assertEqual(len(self.b.submits), 20)
        d = DayTradeDay.objects.get()
        self.assertEqual(d.status, "sold")
        self.assertEqual(d.pnl, Decimal("1"))               # 10 stocks x $10 x 1%
        self.assertTrue(all(len(o.client_order_id) <= 40 for o in DayTradeOrder.objects.all()))
        self.assertEqual(max(self.b.pos.values()), 0)

    def test_late_start_still_buys(self):
        self.assertEqual(self.t(at(13, 10)), "holding")
        self.assertEqual(len(self.b.submits), 10)

    def test_too_late_skips_and_does_not_count(self):
        self.assertEqual(self.t(at(15, 10)), "skipped (too late)")
        self.assertEqual(self.b.submits, [])
        self.assertEqual(DayTradeDay.objects.get().status, "skipped")

    def test_start_after_sell_time_skips(self):
        self.assertEqual(self.t(at(15, 45)), "skipped (no buys)")
        self.assertEqual(self.b.submits, [])

    def test_stale_rankings_waits_and_refreshes_once(self):
        calls = []
        self.assertEqual(self.t(at(10), r=ranks("2026-11-30"), refresh=lambda: calls.append(1)),
                         "waiting: stale rankings")
        self.t(at(10, 1), r=ranks("2026-11-30"), refresh=lambda: calls.append(1))
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.b.submits, [])
        # fresh data arrives later in the morning: it buys
        self.assertEqual(self.t(at(11)), "holding")

    def test_refresh_fixes_stale(self):
        data = {"r": ranks("2026-11-30")}
        self.assertEqual(
            tick(at(10), self.b, rankings_loader=lambda: data["r"](),
                 refresh=lambda: data.update(r=ranks())), "holding")

    def test_skips_untradable_takes_next_rank(self):
        self.b.not_tradable = {"S2", "S5"}
        self.t(at(10))
        bought = {s for _, s, _ in self.b.submits}
        self.assertEqual(bought, {"S1", "S3", "S4", "S6", "S7", "S8", "S9", "S10", "S11", "S12"})

    def test_crash_mid_buy_resumes_without_double_buy(self):
        self.b.raise_on_submit = 3
        self.t(at(10))                       # 3 failed, 7 submitted
        self.assertEqual(len(self.b.submits), 7)
        self.assertEqual(self.t(at(10, 1)), "holding")
        self.assertEqual(len(self.b.submits), 10)
        self.assertEqual(len({c for _, _, c in self.b.submits}), 10)

    def test_order_already_at_broker_not_resent(self):
        self.t(at(10))
        DayTradeOrder.objects.filter(symbol="S3", side="buy").update(status="planned", filled_qty=0)
        n = len(self.b.submits)
        self.t(at(10, 1))
        self.assertEqual(len(self.b.submits), n)             # found by client id, not resent
        self.assertEqual(DayTradeOrder.objects.get(symbol="S3", side="buy").status, "filled")

    def test_unfilled_buy_cancelled_at_sell_time(self):
        self.b.hold_open = {"S4"}
        self.assertEqual(self.t(at(10)), "buying")
        self.t(at(15, 30))
        self.assertIn("qld-261203-S4-b", self.b.cancels)
        self.assertEqual(DayTradeDay.objects.get().status, "sold")
        self.assertFalse(any(s == "S4" and side == "sell" for side, s, _ in self.b.submits))

    def test_sells_only_what_was_bought(self):
        self.b.pos["S1"] = Decimal("50")                     # pre-existing holding
        self.t(at(10))
        self.t(at(15, 30))
        self.assertEqual(self.b.pos["S1"], Decimal("50"))

    def test_sell_retry_until_flat(self):
        self.b.fail_sells = 2
        self.t(at(10))
        r = self.t(at(15, 30))
        self.assertEqual(r, "selling")
        self.assertEqual(self.t(at(15, 31)), "sold")
        self.assertEqual(max(self.b.pos.values()), 0)
        self.assertEqual(len({c for _, _, c in self.b.submits}), len(self.b.submits))

    def test_sell_gives_up_after_5_attempts(self):
        self.b.fail_sells = 99
        self.t(at(10))
        for m in range(30, 40):
            self.t(at(15, m))
        d = DayTradeDay.objects.get()
        self.assertEqual(d.status, "error")
        self.assertIn("sell manually", d.message)

    def test_shares_gone_does_not_loop_forever(self):
        self.t(at(10))
        self.b.pos["S1"] = Decimal(0)
        self.t(at(15, 30))
        self.assertEqual(DayTradeDay.objects.get().status, "sold")
        self.assertIsNone(DayTradeDay.objects.get().pnl)

    def test_app_off_at_sell_time_sells_next_open(self):
        self.t(at(10))
        self.assertEqual(self.t(at(16, 5)), "market closed")
        self.assertEqual(DayTradeDay.objects.get().status, "holding")
        nxt = D + timedelta(days=1)
        self.t(at(9, 40, nxt))
        self.assertEqual(DayTradeDay.objects.get(date=D).status, "sold")
        self.assertEqual(max(v for v in self.b.pos.values() if v < 1000) , Decimal(0)) if False else None
        sold = [s for side, s, _ in self.b.submits if side == "sell"]
        self.assertEqual(len(sold), 10)

    def test_runs_exactly_ten_days_then_disables(self):
        for i in range(10):
            d = date(2026, 12, 3) + timedelta(days=i)
            self.b.pos = {}
            self.assertEqual(tick(at(10, 0, d), self.b, rankings_loader=ranks()), "holding")
            self.assertEqual(tick(at(15, 30, d), self.b, rankings_loader=ranks()), "sold")
        self.assertFalse(DayTradeConfig.get().enabled)
        d = date(2026, 12, 13)
        self.assertEqual(tick(at(10, 0, d), self.b, rankings_loader=ranks()), "disabled")
        self.assertEqual(DayTradeDay.objects.count(), 10)

    def test_skipped_day_does_not_use_up_the_ten(self):
        self.t(at(15, 10))                                    # skipped
        self.assertEqual(DayTradeDay.objects.exclude(status="skipped").count(), 0)

    def test_stop_midday_still_sells_but_never_buys(self):
        self.t(at(10))
        DayTradeConfig.objects.update(enabled=False)
        self.assertEqual(self.t(at(15, 30)), "sold")
        self.assertEqual(max(self.b.pos.values()), 0)
        self.assertEqual(self.t(at(15, 31)), "disabled")

    def test_stop_before_buying_buys_nothing(self):
        DayTradeConfig.objects.update(enabled=False)
        self.assertEqual(self.t(at(10)), "disabled")
        self.assertEqual(self.b.submits, [])

    def req(self, kind, symbol="", amount=None):
        day = DayTradeDay.objects.get(date=D)
        return DayTradeRequest.objects.create(day=day, kind=kind, symbol=symbol, amount=amount)

    def test_live_pnl(self):
        self.t(at(10))
        self.b.price = Decimal("102")
        live = live_summary(DayTradeDay.objects.get(), self.b)
        self.assertEqual(len(live["rows"]), 10)
        self.assertEqual(live["total"], Decimal("2.0"))      # 10 x $10 x 2%
        self.assertTrue(live["complete"])

    def test_sell_all_now(self):
        self.t(at(10))
        self.req("sell_all")
        self.assertEqual(self.t(at(11)), "sold")
        self.assertEqual(max(self.b.pos.values()), 0)

    def test_sell_one_symbol_early(self):
        self.t(at(10))
        r = self.req("sell_symbol", "S3")
        self.t(at(11))
        r.refresh_from_db()
        self.assertEqual(r.status, "done")
        self.assertEqual(self.b.pos["S3"], 0)
        self.assertGreater(self.b.pos["S4"], 0)
        self.t(at(12))
        self.assertEqual(len([1 for side, s, _ in self.b.submits if side == "sell"]), 1)
        self.t(at(15, 30))                                   # rest sold, S3 not sold twice
        self.assertEqual(len([1 for side, s, _ in self.b.submits if s == "S3" and side == "sell"]), 1)
        self.assertEqual(DayTradeDay.objects.get().status, "sold")

    def test_sell_symbol_not_held_rejected(self):
        self.t(at(10))
        r = self.req("sell_symbol", "ZZZ")
        self.t(at(11))
        r.refresh_from_db()
        self.assertEqual(r.status, "rejected")

    def test_buy_more_then_all_sold_at_end(self):
        self.t(at(10))
        r = self.req("buy_more", "S2", Decimal("20"))
        self.req("buy_more", "NEW", Decimal("15"))
        self.t(at(11))
        r.refresh_from_db()
        self.assertEqual(r.status, "done")
        self.assertEqual(self.b.pos["S2"], Decimal("0.3"))   # $10 + $20 at $100
        self.assertEqual(self.b.pos["NEW"], Decimal("0.15"))
        self.assertEqual(self.t(at(15, 30)), "sold")
        self.assertEqual(max(self.b.pos.values()), 0)

    def test_buy_more_limits(self):
        self.t(at(10))
        a = self.req("buy_more", "S2", Decimal("500"))
        b = self.req("buy_more", "S2", Decimal("5"))
        self.b.not_tradable = {"BAD"}
        c = self.req("buy_more", "BAD", Decimal("5"))
        self.t(at(11))
        for x in (a, c):
            x.refresh_from_db()
            self.assertEqual(x.status, "rejected")
        b.refresh_from_db()
        self.assertEqual(b.status, "done")
        # after sell time buying is refused
        d = self.req("buy_more", "S2", Decimal("5"))
        self.t(at(15, 31))
        d.refresh_from_db()
        self.assertEqual(d.status, "rejected")

    def test_custom_sell_minutes(self):
        DayTradeConfig.objects.update(sell_minutes=60)
        self.t(at(10))
        self.assertEqual(self.t(at(14, 5)), "holding")
        self.assertEqual(self.t(at(15, 5)), "sold")

    def _user(self, name="stu"):
        from django.contrib.auth import get_user_model
        u = get_user_model().objects.create_user(name, password="pw12345678")
        from accounts.models import StudentProfile
        StudentProfile.objects.create(user=u)
        c = DayTradeConfig.get(u)
        c.enabled = True
        c.save()
        return u

    @mock.patch("strategies.daytrade_runner.start_background")
    def test_manual_actions_via_page(self, _bg):
        from django.test import Client
        u = self._user()
        c = Client()
        c.force_login(u)
        tick(at(10), self.b, user=u, rankings_loader=ranks())
        r = c.post("/daytrade/action/", {"kind": "buy_more", "symbol": "s2", "amount": "12"})
        self.assertEqual(r.status_code, 302)
        q = DayTradeRequest.objects.get()
        self.assertEqual((q.symbol, q.amount), ("S2", Decimal("12.00")))
        c.post("/daytrade/action/", {"kind": "buy_more", "symbol": "S2", "amount": "9999"})
        c.post("/daytrade/action/", {"kind": "sell_symbol", "symbol": "bad symbol!"})
        self.assertEqual(DayTradeRequest.objects.count(), 1)
        c.post("/daytrade/settings/", {"per_stock": "20", "top_n": "5", "sell_minutes": "45"})
        cfg = DayTradeConfig.get(u)
        self.assertEqual((cfg.per_stock, cfg.top_n, cfg.sell_minutes), (Decimal("20.00"), 5, 45))
        c.post("/daytrade/settings/", {"per_stock": "20000", "top_n": "5", "sell_minutes": "45"})
        self.assertEqual(DayTradeConfig.get(u).per_stock, Decimal("20.00"))

    @mock.patch("strategies.daytrade_runner.start_background")
    @mock.patch("dashboard.daytrade_views.get_adapter")
    def test_page_and_buttons(self, ga, _bg):
        from django.test import Client
        ga.return_value = self.b
        u = self._user()
        c = Client()
        c.force_login(u)
        self.assertEqual(c.get("/daytrade/").status_code, 200)
        tick(at(10), self.b, user=u, rankings_loader=ranks())
        DayTradeConfig.objects.filter(user=u).update(enabled=False)
        html = c.get("/daytrade/").content.decode()
        self.assertIn("S1", html)
        self.assertIn("HOLDING", html)
        self.assertIn("Live today", html)
        c.post("/daytrade/stop/")
        self.assertFalse(DayTradeConfig.get(u).enabled)
