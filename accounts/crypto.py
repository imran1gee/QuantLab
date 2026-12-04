"""Encrypts students' broker keys at rest (Fernet).

The key comes from QUANTLAB_ENCRYPTION_KEY, or is created once in
data/.fernet_key. Back that key up: without it saved keys cannot be read
(students would simply re-enter them).
"""

import os

from cryptography.fernet import Fernet
from django.conf import settings

_fernet = None


def _load_key():
    key = os.environ.get("QUANTLAB_ENCRYPTION_KEY")
    if key:
        return key.encode()
    path = settings.BASE_DIR / "data" / ".fernet_key"
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        path.write_bytes(Fernet.generate_key())
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path.read_bytes().strip()


def _f():
    global _fernet
    if _fernet is None:
        _fernet = Fernet(_load_key())
    return _fernet


def encrypt(text):
    return _f().encrypt(text.encode()).decode()


def decrypt(token):
    return _f().decrypt(token.encode()).decode()
