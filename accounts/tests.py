import os
import tempfile
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core import signing
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from accounts.models import StudentProfile
from brokers import context
from brokers.context import NoKeys, credentials_for
from portfolio import filelock
from portfolio.models import DayTradeConfig, DayTradeDay
from strategies import daytrade_runner
from strategies.test_daytrade import FakeBroker, at, ranks

User = get_user_model()


def make_user(name, key=None, secret=None, superuser=False):
    u = User.objects.create_user(name, password="pw12345678", is_superuser=superuser, is_staff=superuser)
    p = StudentProfile.objects.create(user=u)
    if key:
        p.set_keys(key, secret)
    return u


class AuthGate(TestCase):
    PRIVATE = ["/", "/rankings/", "/strategies/", "/backtesting/", "/signals/", "/portfolios/",
               "/brokers/", "/trade/", "/daytrade/", "/account/", "/sync/status/"]
    PUBLIC = ["/login/", "/register/", "/manifest.webmanifest", "/sw.js", "/offline/", "/pwa/icon-192.png"]

    def test_anonymous_is_sent_to_login(self):
        c = Client()
        for url in self.PRIVATE:
            r = c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertTrue(r["Location"].startswith("/login/"), url)

    def test_anonymous_posts_are_blocked(self):
        c = Client()
        for url in ["/execute/", "/sync/start/", "/daytrade/start/", "/daytrade/action/",
                    "/account/keys/", "/trade/"]:
            r = c.post(url, {})
            self.assertEqual(r.status_code, 302, url)
            self.assertTrue(r["Location"].startswith("/login/"), url)

    def test_public_pages_open(self):
        c = Client()
        for url in self.PUBLIC:
            self.assertEqual(c.get(url).status_code, 200, url)

    def test_pwa_files(self):
        c = Client()
        m = c.get("/manifest.webmanifest").json()
        self.assertEqual(m["display"], "standalone")
        self.assertTrue(any(i["sizes"] == "512x512" for i in m["icons"]))
        sw = c.get("/sw.js")
        self.assertEqual(sw["Service-Worker-Allowed"], "/")
        self.assertIn(b"fetch", b"".join(sw.streaming_content))
        self.assertEqual(c.get("/pwa/nope.png").status_code, 404)

    def test_login_page_has_manifest_and_no_nav_links(self):
        html = Client().get("/login/").content.decode()
        self.assertIn("manifest.webmanifest", html)
        self.assertNotIn('href="/trade/"', html)


class Registration(TestCase):
    def post(self, code, c=None):
        return (c or Client()).post("/register/", {
            "username": "newbie", "password1": "Zx9!kqLm4v", "password2": "Zx9!kqLm4v",
            "invite_code": code})

    def test_closed_without_invite_env(self):
        with mock.patch.dict(os.environ, {"QUANTLAB_INVITE_CODE": ""}):
            self.assertIn("closed", Client().get("/register/").content.decode())
            self.post("anything")
        self.assertFalse(User.objects.filter(username="newbie").exists())

    def test_wrong_code_rejected(self):
        with mock.patch.dict(os.environ, {"QUANTLAB_INVITE_CODE": "class-2026"}):
            r = self.post("guess")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(username="newbie").exists())

    def test_right_code_creates_student_not_staff(self):
        with mock.patch.dict(os.environ, {"QUANTLAB_INVITE_CODE": "class-2026"}):
            c = Client()
            r = self.post("class-2026", c)
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username="newbie")
        self.assertFalse(u.is_superuser or u.is_staff)
        self.assertTrue(StudentProfile.objects.filter(user=u).exists())
        self.assertEqual(c.get("/account/").status_code, 200)       # logged in


class LoginThrottle(TestCase):
    def test_five_failures_lock_even_the_right_password(self):
        cache.clear()
        make_user("amy")
        c = Client()
        for _ in range(5):
            c.post("/login/", {"username": "amy", "password": "wrong"})
        r = c.post("/login/", {"username": "amy", "password": "pw12345678"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Too many", r.content.decode())
        cache.clear()


class KeyStorage(TestCase):
    def test_encrypted_at_rest_and_roundtrip(self):
        u = make_user("amy", "PKAMYKEY12345", "amysecret-ABCDEFGH")
        raw = StudentProfile.objects.get(user=u)
        self.assertNotIn("PKAMYKEY12345", raw.alpaca_key_enc)
        self.assertNotIn("amysecret", raw.alpaca_secret_enc)
        self.assertEqual(raw.get_keys(), ("PKAMYKEY12345", "amysecret-ABCDEFGH"))
        self.assertEqual(raw.key_hint, "2345")

    def test_save_validates_paper_keys_first(self):
        u = make_user("amy")
        c = Client(); c.force_login(u)
        with mock.patch("accounts.views._validate_paper_keys", return_value="rejected"):
            c.post("/account/keys/", {"api_key": "PKBADKEY12345", "secret_key": "badsecret12345"})
        self.assertFalse(StudentProfile.objects.get(user=u).has_keys)
        with mock.patch("accounts.views._validate_paper_keys", return_value=""):
            c.post("/account/keys/", {"api_key": "PKGOODKEY1234", "secret_key": "goodsecret12345"})
        self.assertTrue(StudentProfile.objects.get(user=u).has_keys)

    def test_page_never_shows_the_secret(self):
        u = make_user("amy", "PKAMYKEY12345", "amysecret-ABCDEFGH")
        c = Client(); c.force_login(u)
        html = c.get("/account/").content.decode()
        self.assertIn("2345", html)
        self.assertNotIn("PKAMYKEY12345", html)
        self.assertNotIn("amysecret", html)

    def test_remove_keys_also_stops_day_trading(self):
        u = make_user("amy", "PKAMYKEY12345", "amysecret-ABCDEFGH")
        cfg = DayTradeConfig.get(u); cfg.enabled = True; cfg.save()
        c = Client(); c.force_login(u)
        c.post("/account/keys/remove/")
        self.assertFalse(StudentProfile.objects.get(user=u).has_keys)
        self.assertFalse(DayTradeConfig.get(u).enabled)


class KeyIsolation(TestCase):
    ENV = {"ALPACA_API_KEY": "OWNER-ENV-KEY", "ALPACA_SECRET_KEY": "OWNER-ENV-SECRET"}

    def setUp(self):
        self.a = make_user("amy", "PKAMYKEY12345", "amysecret-ABCDEFGH")
        self.b = make_user("ben", "PKBENKEY12345", "bensecret-ABCDEFGH")
        self.none = make_user("cat")
        self.owner = make_user("owner", superuser=True)

    def test_each_user_gets_only_their_own_keys(self):
        with mock.patch.dict(os.environ, self.ENV):
            self.assertEqual(credentials_for(self.a)[0], "PKAMYKEY12345")
            self.assertEqual(credentials_for(self.b)[0], "PKBENKEY12345")
            self.assertEqual(credentials_for(self.owner)[0], "OWNER-ENV-KEY")
            with self.assertRaises(NoKeys):                   # student with no keys
                credentials_for(self.none)
            with self.assertRaises(NoKeys):
                credentials_for(AnonymousUser())

    def test_student_without_keys_never_falls_back_to_owner_keys(self):
        with mock.patch.dict(os.environ, self.ENV), \
             mock.patch("brokers.alpaca_client.TradingClient") as tc:
            c = Client(); c.force_login(self.none)
            for url in ["/", "/portfolios/", "/brokers/", "/signals/"]:
                c.get(url)
            for call in tc.call_args_list:
                self.assertNotIn("OWNER-ENV-KEY", call.args)
            self.assertEqual(tc.call_count, 0)

    def test_requests_use_the_logged_in_users_keys(self):
        with mock.patch.dict(os.environ, self.ENV), \
             mock.patch("brokers.alpaca_client.TradingClient") as tc:
            for user, key in ((self.a, "PKAMYKEY12345"), (self.b, "PKBENKEY12345")):
                tc.reset_mock()
                c = Client(); c.force_login(user)
                c.get("/portfolios/")
                self.assertTrue(tc.called)
                self.assertEqual({call.args[0] for call in tc.call_args_list}, {key})
        self.assertIsNone(context.current())                  # cleared after each request

    def test_owner_without_own_keys_uses_env_keys(self):
        with mock.patch.dict(os.environ, self.ENV), \
             mock.patch("brokers.alpaca_client.TradingClient") as tc:
            c = Client(); c.force_login(self.owner)
            c.get("/portfolios/")
            self.assertEqual(tc.call_args.args[0], "OWNER-ENV-KEY")


class OwnerOnly(TestCase):
    def setUp(self):
        self.stu = make_user("amy", "PKAMYKEY12345", "amysecret-ABCDEFGH")
        self.owner = make_user("owner", superuser=True)

    def test_student_cannot_execute_sync_or_use_webull(self):
        c = Client(); c.force_login(self.stu)
        self.assertEqual(c.post("/execute/", {"confirm": "yes"}).status_code, 403)
        self.assertEqual(c.post("/sync/start/").status_code, 403)
        html = c.get("/trade/").content.decode()
        self.assertNotIn('value="webull"', html)
        r = c.post("/trade/", {"action": "preview", "broker": "webull", "symbol": "SPY",
                               "side": "buy", "order_type": "market", "method": "dollars", "amount": "5"})
        self.assertIn("not available", r.content.decode())
        self.assertNotIn("?broker=webull", c.get("/portfolios/").content.decode())

    def test_owner_sees_webull_and_sync(self):
        c = Client(); c.force_login(self.owner)
        self.assertIn('value="webull"', c.get("/trade/").content.decode())

    def test_student_cannot_pick_webull_for_day_trading(self):
        c = Client(); c.force_login(self.stu)
        with mock.patch("strategies.daytrade_runner.start_background"):
            c.post("/daytrade/start/", {"broker": "webull"})
        self.assertEqual(DayTradeConfig.get(self.stu).broker, "alpaca")

    def test_manual_order_token_is_bound_to_the_user(self):
        c = Client(); c.force_login(self.stu)
        token = signing.dumps({"order": {"broker": "alpaca"}, "id": "ql-x", "u": self.owner.id},
                              salt="quantlab-manual")
        r = c.post("/trade/", {"action": "confirm", "token": token})
        self.assertIn("another session", r.content.decode())

    def test_day_trade_start_needs_keys(self):
        nokeys = make_user("cat")
        c = Client(); c.force_login(nokeys)
        with mock.patch("strategies.daytrade_runner.start_background") as sb:
            c.post("/daytrade/start/", {"broker": "alpaca"})
        self.assertFalse(DayTradeConfig.get(nokeys).enabled)
        self.assertFalse(sb.called)


class PerUserDayTrading(TestCase):
    def setUp(self):
        self.a = make_user("amy", "PKAMYKEY12345", "amysecret-ABCDEFGH")
        self.b = make_user("ben", "PKBENKEY12345", "bensecret-ABCDEFGH")
        for u in (self.a, self.b):
            c = DayTradeConfig.get(u); c.enabled = True; c.save()
        self.fakes = {self.a.id: FakeBroker(), self.b.id: FakeBroker()}

    def factory(self, name, user=None):
        return self.fakes[user.id]

    def run_round(self, now, adapters=None):
        from strategies import daytrade
        adapters = {} if adapters is None else adapters
        with mock.patch.object(daytrade_runner, "get_adapter", self.factory), \
             mock.patch.object(daytrade_runner, "datetime") as dt, \
             mock.patch.object(daytrade_runner, "tick", wraps=daytrade.tick) as tk:
            dt.now.return_value = now
            real_tick = daytrade.tick
            tk.side_effect = lambda n, ad, user=None, refresh=None: real_tick(
                n, ad, user=user, rankings_loader=ranks(), refresh=refresh)
            daytrade_runner._round(adapters)
        return adapters

    def test_each_user_trades_on_their_own_account_only(self):
        self.run_round(at(10))
        self.assertEqual(len(self.fakes[self.a.id].submits), 10)
        self.assertEqual(len(self.fakes[self.b.id].submits), 10)
        self.assertEqual(DayTradeDay.objects.filter(user=self.a).count(), 1)
        self.assertEqual(DayTradeDay.objects.filter(user=self.b).count(), 1)
        self.run_round(at(10, 1))                                  # no double buys
        self.assertEqual(len(self.fakes[self.a.id].submits), 10)

    def test_only_one_user_stopped_leaves_other_running(self):
        DayTradeConfig.objects.filter(user=self.b).update(enabled=False)
        self.run_round(at(10))
        self.assertEqual(len(self.fakes[self.a.id].submits), 10)
        self.assertEqual(len(self.fakes[self.b.id].submits), 0)

    def test_one_users_broken_keys_do_not_stop_others(self):
        def bad_factory(name, user=None):
            if user.id == self.a.id:
                raise RuntimeError("bad keys")
            return self.fakes[user.id]
        with mock.patch.object(daytrade_runner, "get_adapter", bad_factory), \
             mock.patch.object(daytrade_runner, "datetime") as dt:
            dt.now.return_value = at(10)
            daytrade_runner._round({})
        self.assertIn("Problem", DayTradeConfig.get(self.a).message)

    def test_pages_show_only_own_days(self):
        self.run_round(at(10))
        c = Client(); c.force_login(self.a)
        with mock.patch("dashboard.daytrade_views.get_adapter", return_value=self.fakes[self.a.id]), \
             mock.patch("strategies.daytrade_runner.start_background"):
            html = c.get("/daytrade/").content.decode()
        self.assertIn("Live today", html)
        other = DayTradeDay.objects.get(user=self.b)
        c2 = Client(); c2.force_login(self.a)
        # ben's manual-request cannot be created through amy's session
        from portfolio.models import DayTradeRequest
        c2.post("/daytrade/action/", {"kind": "sell_all"})
        self.assertEqual(DayTradeRequest.objects.filter(day=other).count(), 0)
        self.assertEqual(DayTradeRequest.objects.filter(day__user=self.a).count(), 1)


class FileLock(TestCase):
    def test_lock_excludes_second_holder(self):
        path = os.path.join(tempfile.mkdtemp(), "x.lock")
        h = filelock.try_lock(path)
        self.assertIsNotNone(h)
        self.assertTrue(filelock.is_locked(path))
        self.assertIsNone(filelock.try_lock(path))
        filelock.unlock(h)
        self.assertFalse(filelock.is_locked(path))
