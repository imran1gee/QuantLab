from django.contrib import admin
from django.urls import path
from django.contrib.auth.views import LogoutView
from accounts import views as acc
from dashboard import views, sync_views, daytrade_views, pwa_views

urlpatterns = [
    path("login/", acc.ThrottledLoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("register/", acc.register, name="register"),
    path("account/", acc.account, name="account"),
    path("account/keys/", acc.save_keys, name="save_keys"),
    path("account/keys/remove/", acc.remove_keys, name="remove_keys"),
    path("account/password/", acc.PasswordChange.as_view(), name="password"),
    path("manifest.webmanifest", pwa_views.manifest),
    path("sw.js", pwa_views.service_worker),
    path("offline/", pwa_views.offline),
    path("pwa/<str:name>", pwa_views.icon),
    path("trade/", views.manual_trade, name="manual_trade"),
    path("execute/", views.execute_trades),
    path("admin/", admin.site.urls),
    path("", views.home, name="home"),
    path("rankings/", sync_views.rankings, name="rankings"),
    path("sync/start/", sync_views.sync_start, name="sync_start"),
    path("sync/status/", sync_views.sync_status, name="sync_status"),
    path("strategies/", views.strategy_list, name="strategies"),
    path("backtesting/", views.backtesting, name="backtesting"),
    path("signals/", views.signals, name="signals"),
    path("portfolios/", views.portfolios, name="portfolios"),
    path("brokers/", views.broker_list, name="brokers"),
    path("daytrade/", daytrade_views.daytrade, name="daytrade"),
    path("daytrade/start/", daytrade_views.daytrade_start, name="daytrade_start"),
    path("daytrade/stop/", daytrade_views.daytrade_stop, name="daytrade_stop"),
    path("daytrade/action/", daytrade_views.daytrade_action, name="daytrade_action"),
    path("daytrade/settings/", daytrade_views.daytrade_settings, name="daytrade_settings"),
]
