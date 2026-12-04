from django.conf import settings
from django.db import models
from django.utils import timezone

from accounts import crypto


class StudentProfile(models.Model):
    """Holds a user's own Alpaca PAPER keys, encrypted."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="profile")
    alpaca_key_enc = models.TextField(blank=True, default="")
    alpaca_secret_enc = models.TextField(blank=True, default="")
    key_hint = models.CharField(max_length=8, blank=True, default="")   # last 4 chars of the key id
    keys_saved_at = models.DateTimeField(null=True, blank=True)

    @property
    def has_keys(self):
        return bool(self.alpaca_key_enc and self.alpaca_secret_enc)

    def set_keys(self, key, secret):
        self.alpaca_key_enc = crypto.encrypt(key)
        self.alpaca_secret_enc = crypto.encrypt(secret)
        self.key_hint = key[-4:]
        self.keys_saved_at = timezone.now()
        self.save()

    def clear_keys(self):
        self.alpaca_key_enc = self.alpaca_secret_enc = self.key_hint = ""
        self.keys_saved_at = None
        self.save()

    def get_keys(self):
        return crypto.decrypt(self.alpaca_key_enc), crypto.decrypt(self.alpaca_secret_enc)

    def __str__(self):
        return f"Profile({self.user})"
