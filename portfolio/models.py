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
