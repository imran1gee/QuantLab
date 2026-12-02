from django.contrib import admin
from django.urls import path
from dashboard import views, sync_views

urlpatterns = [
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
]
