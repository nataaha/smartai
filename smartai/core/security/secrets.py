"""Symmetric encryption of secrets stored at rest (connection tokens, passwords).

Fernet (AES-128-CBC + HMAC-SHA256) with the key from `http_connectors.secret_key`.
Without one a key is derived from `auth_hmac_secret`, which keeps development
working but ties stored secrets to that value — set a real key in production
(`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
"""

from __future__ import annotations

import base64
import logging
from functools import lru_cache
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from smartai.core.settings import Settings, get_base_settings

logger = logging.getLogger(__name__)

__all__ = ("SecretBox", "SecretDecryptionError", "get_secret_box")


class SecretDecryptionError(ValueError):
    """The stored value was not encrypted with the configured key."""


def _derive_key(secret: str) -> bytes:
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"smartai-secret-box").derive(
        secret.encode()
    )
    return base64.urlsafe_b64encode(raw)


class SecretBox:
    def __init__(self, key: str | bytes) -> None:
        self._fernet = Fernet(key)

    @classmethod
    def from_settings(cls, settings: Optional[Settings] = None) -> "SecretBox":
        s = settings or get_base_settings()
        if s.http_connectors.secret_key:
            return cls(s.http_connectors.secret_key)
        logger.warning("http_connectors.secret_key is not set; deriving it from auth_hmac_secret")
        return cls(_derive_key(s.auth_hmac_secret))

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise SecretDecryptionError("stored secret cannot be decrypted with the configured key") from exc


@lru_cache
def get_secret_box() -> SecretBox:
    return SecretBox.from_settings()
