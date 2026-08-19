"""Symmetric encryption (Fernet) for stored secrets and OAuth tokens.

A Fernet key is taken from ``settings.ENCRYPTION_KEY`` when provided. When it is
not set (typical for local development), a stable key is derived from
``settings.SECRET_KEY`` so encryption works out-of-the-box without configuration.
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def _resolve_key() -> bytes:
    if settings.ENCRYPTION_KEY:
        return settings.ENCRYPTION_KEY.encode()
    # Derive a 32-byte url-safe base64 key from SECRET_KEY for dev convenience.
    digest = hashlib.sha256(settings.SECRET_KEY.encode()).digest()
    return base64.urlsafe_b64encode(digest)


class FernetCipher:
    def __init__(self, key: bytes | None = None) -> None:
        self._fernet = Fernet(key or _resolve_key())

    def encrypt(self, plaintext: str) -> str:
        if plaintext is None:
            return None  # type: ignore[return-value]
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        if token is None:
            return None  # type: ignore[return-value]
        return self._fernet.decrypt(token.encode()).decode()

    def is_encrypted(self, value: str) -> bool:
        """Best-effort check whether a stored value looks like a Fernet token."""
        if not value:
            return False
        try:
            self._fernet.decrypt(value.encode())
            return True
        except (InvalidToken, Exception):
            return False


# Module-level singleton used across the app.
cipher = FernetCipher()