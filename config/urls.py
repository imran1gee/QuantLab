from django.contrib import admin
from django.urls import path
from dashboard import views

urlpatterns = [
    path("trade/", views.manual_trade, name="manual_trade"),
    path("execute/", views.execute_trades),
    path("admin/", admin.site.urls),
    path("", views.home, name="home"),
    path("rankings/", views.rankings, name="rankings"),
    path("strategies/", views.strategy_list, name="strategies"),
    path("backtesting/", views.backtesting, name="backtesting"),
    path("signals/", views.signals, name="signals"),
    path("portfolios/", views.portfolios, name="portfolios"),
    path("brokers/", views.broker_list, name="brokers"),
]
