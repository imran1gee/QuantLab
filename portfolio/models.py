from django.db import models


class Security(models.Model):
    symbol = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=500)
    exchange = models.CharField(max_length=20)
    tradable = models.BooleanField(default=True)
    active = models.BooleanField(default=True)
    fractionable = models.BooleanField(default=False)
    shortable = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["symbol"]

    def __str__(self):
        return self.symbol


class PriceBar(models.Model):
    """One daily bar for one symbol.

    `date` is the trading date in New York time. `is_final` is False while
    the day is still in progress (an intraday snapshot that the next sync
    overwrites) and True once the day has closed.
    """

    symbol = models.CharField(max_length=32)
    date = models.DateField()
    open = models.FloatField()
    high = models.FloatField()
    low = models.FloatField()
    close = models.FloatField()
    volume = models.BigIntegerField()
    trade_count = models.IntegerField(null=True, blank=True)
    vwap = models.FloatField(null=True, blank=True)
    is_final = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["symbol", "date"]
        constraints = [
            models.UniqueConstraint(
                fields=["symbol", "date"],
                name="unique_symbol_date",
            )
        ]
        indexes = [
            models.Index(fields=["date"], name="pricebar_date_idx"),
        ]

    def __str__(self):
        return f"{self.symbol} {self.date}"


class SyncState(models.Model):
    """Single-row record of sync activity, read by the dashboard."""

    IDLE = "idle"
    RUNNING = "running"
    ERROR = "error"
    STATUS_CHOICES = [
        (IDLE, "Idle"),
        (RUNNING, "Running"),
        (ERROR, "Error"),
    ]

    last_list_refresh = models.DateTimeField(null=True, blank=True)
    last_click_sync = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default=IDLE
    )
    progress_done = models.IntegerField(default=0)
    progress_total = models.IntegerField(default=0)
    message = models.TextField(blank=True, default="")

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1  # enforce a single row
        super().save(*args, **kwargs)

    def __str__(self):
        return f"SyncState({self.status})"


class MissingDay(models.Model):
    """A completed trading day for which the data source has no bar.

    Recorded once so the sync does not ask for the same unfillable day on
    every click (thinly traded IEX days, renamed tickers, etc.).
    """

    symbol = models.CharField(max_length=32)
    date = models.DateField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["symbol", "date"],
                name="unique_missing_symbol_date",
            )
        ]

    def __str__(self):
        return f"{self.symbol} {self.date} (no data)"


class DayTradeConfig(models.Model):
    """One row per user. `enabled` is the kill switch."""

    BROKERS = [("alpaca", "Alpaca"), ("webull", "Webull")]

    # null only for rows created before accounts existed (see `claim_legacy`)
    user = models.OneToOneField("auth.User", null=True, blank=True, on_delete=models.CASCADE,
                                related_name="daytrade_config")
    enabled = models.BooleanField(default=False)
    broker = models.CharField(max_length=10, choices=BROKERS, default="alpaca")
    per_stock = models.DecimalField(max_digits=10, decimal_places=2, default=10)
    top_n = models.PositiveSmallIntegerField(default=10)
    max_days = models.PositiveSmallIntegerField(default=10)
    sell_minutes = models.PositiveSmallIntegerField(default=30)   # sell this long before the close
    message = models.CharField(max_length=300, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get(cls, user=None):
        obj, _ = cls.objects.get_or_create(user=user)
        return obj


class DayTradeDay(models.Model):
    """One trading day of the day-trade experiment."""

    PENDING, BUYING, HOLDING, SOLD, SKIPPED, ERROR = (
        "pending", "buying", "holding", "sold", "skipped", "error")
    FINISHED = (SOLD, SKIPPED, ERROR)

    user = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.CASCADE,
                             related_name="daytrade_days")
    date = models.DateField()
    broker = models.CharField(max_length=10)
    status = models.CharField(max_length=10, default=PENDING)
    message = models.CharField(max_length=300, blank=True, default="")
    refresh_tried = models.BooleanField(default=False)
    sell_now = models.BooleanField(default=False)       # "sell everything now" was pressed
    pnl = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["user", "date"], name="unique_daytrade_user_date"),
        ]

    @property
    def counts_toward_limit(self):
        # a day counts once money was committed (skipped days do not)
        return self.status != self.SKIPPED

    def __str__(self):
        return f"{self.date} {self.status}"


class DayTradeOrder(models.Model):
    """Every order the strategy places. client_order_id makes it idempotent."""

    PLANNED, SUBMITTED, FILLED, CANCELLED, FAILED = (
        "planned", "submitted", "filled", "cancelled", "failed")

    day = models.ForeignKey(DayTradeDay, on_delete=models.CASCADE, related_name="orders")
    symbol = models.CharField(max_length=32)
    rank = models.PositiveSmallIntegerField(default=0)
    side = models.CharField(max_length=4)               # buy / sell
    attempt = models.PositiveSmallIntegerField(default=1)
    client_order_id = models.CharField(max_length=40)
    status = models.CharField(max_length=10, default=PLANNED)
    notional = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    qty = models.DecimalField(max_digits=18, decimal_places=9, null=True, blank=True)
    filled_qty = models.DecimalField(max_digits=18, decimal_places=9, default=0)
    avg_price = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    note = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        ordering = ["day_id", "rank", "side", "attempt"]
        constraints = [
            models.UniqueConstraint(fields=["day", "client_order_id"], name="unique_order_cid_per_day"),
        ]

    @property
    def value(self):
        if self.avg_price is None:
            return None
        return self.filled_qty * self.avg_price


class DayTradeRequest(models.Model):
    """A manual action queued from the page; the trading loop carries it out."""

    BUY_MORE, SELL_SYMBOL, SELL_ALL = "buy_more", "sell_symbol", "sell_all"

    day = models.ForeignKey(DayTradeDay, on_delete=models.CASCADE, related_name="requests")
    kind = models.CharField(max_length=12)
    symbol = models.CharField(max_length=32, blank=True, default="")
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=8, default="pending")   # pending/done/rejected
    note = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
