"""Which Alpaca keys does this request use?

A middleware stores the logged-in user for the duration of a request.
    - a student   -> their own saved keys (never anyone else's)
    - the owner   -> own saved keys if present, otherwise the .env keys
    - no user set -> background jobs / commands use the .env keys
"""

import os
import threading

_local = threading.local()


class NoKeys(Exception):
    """The user has not saved Alpaca paper keys yet."""


def set_user(user):
    _local.user = user


def clear():
    _local.user = None


def current():
    return getattr(_local, "user", None)


def _env_keys():
    return os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"]


def credentials_for(user):
    if user is None:
        return _env_keys()
    profile = getattr(user, "profile", None) if user.pk else None
    try:
        if profile is not None and profile.has_keys:
            return profile.get_keys()
    except Exception:  # noqa: BLE001  (row missing / unreadable)
        pass
    if user.is_superuser:
        return _env_keys()
    raise NoKeys("Add your Alpaca paper keys on the Account page first.")


def alpaca_credentials():
    return credentials_for(current())


def require_owner():
    u = current()
    if u is not None and not u.is_superuser:
        raise PermissionError("Not available for student accounts.")
