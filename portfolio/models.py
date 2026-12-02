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
