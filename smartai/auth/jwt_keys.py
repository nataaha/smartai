"""Signing and verification keys for the access tokens this API issues.

Tokens are signed asymmetrically, so any service can verify them from the public
JWKS (`GET /auth/.well-known/jwks.json`) without being able to mint one.

The key comes from one of two places (`auth.mobile.signing_key_source`):

* **The Casdoor application's cert** — Casdoor already generated a key pair for
  the application (Certs page; the application's `cert` field names it). Its
  private key is downloaded with the application's client credentials
  (`CasdoorClient.signing_cert`), kept in memory only, and re-read every
  `casdoor_key_refresh_seconds`, so a rotation in Casdoor reaches this API. The
  `kid` is the cert's name, exactly as in Casdoor's own tokens.
* **A PEM file** — `signing_key_file`, with a `kid` derived from the public key.

Either way, a replaced key stays accepted for verification (`KeySet.rotate`) so
the tokens it signed keep working until they expire.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from smartai.core.settings import MobileAuthSettings

if TYPE_CHECKING:
    from smartai.auth.casdoor_models import CasdoorCert

logger = logging.getLogger(__name__)

__all__ = ("KeySet", "SigningKey")

#: Superseded keys kept per kid; older ones have long outlived their tokens.
_MAX_KEYS_PER_KID = 3


def _algorithm(key: Any) -> str:
    if isinstance(key, (ec.EllipticCurvePrivateKey, ec.EllipticCurvePublicKey)):
        curve = key.curve.name
        algorithms = {"secp256r1": "ES256", "secp384r1": "ES384", "secp521r1": "ES512"}
        if curve not in algorithms:
            raise ValueError(f"unsupported EC curve {curve}")
        return algorithms[curve]
    if isinstance(key, (rsa.RSAPrivateKey, rsa.RSAPublicKey)):
        if key.key_size < 2048:
            raise ValueError("RSA signing keys must be at least 2048 bits")
        return "RS256"
    if isinstance(key, (ed25519.Ed25519PrivateKey, ed25519.Ed25519PublicKey)):
        return "EdDSA"
    raise ValueError(f"unsupported key type {type(key).__name__}")


def _kid(public_key: Any) -> str:
    der = public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return base64.urlsafe_b64encode(hashlib.sha256(der).digest()[:16]).decode().rstrip("=")


@dataclass(frozen=True)
class SigningKey:
    kid: str
    algorithm: str
    public_key: Any
    private_key: Any = None

    @classmethod
    def from_pem(cls, pem: bytes) -> "SigningKey":
        if b"PRIVATE KEY" in pem:
            private = serialization.load_pem_private_key(pem, password=None)
            public = private.public_key()
        else:
            private, public = None, serialization.load_pem_public_key(pem)
        return cls(kid=_kid(public), algorithm=_algorithm(public), public_key=public, private_key=private)

    @classmethod
    def from_casdoor(cls, cert: "CasdoorCert") -> "SigningKey":
        """The Casdoor cert's key pair, `kid` = cert name (what Casdoor itself uses)."""
        private = serialization.load_pem_private_key(
            cert.private_key.get_secret_value().encode(), password=None
        )
        public = private.public_key()
        algorithm = _algorithm(public)
        declared = (cert.crypto_algorithm or "").upper()
        # Keep the variant Casdoor signs with (RS512, PS256, ...) when it fits the key.
        if declared and declared[:2] in {"RS", "PS"} and algorithm == "RS256":
            algorithm = declared
        elif declared and declared != algorithm:
            logger.warning(
                "Casdoor cert %s declares %s but holds a %s key; signing with %s",
                cert.name, declared, type(public).__name__, algorithm,
            )
        return cls(kid=cert.name, algorithm=algorithm, public_key=public, private_key=private)

    def same_key(self, other: "SigningKey") -> bool:
        return _kid(self.public_key) == _kid(other.public_key) and self.kid == other.kid

    def jwk(self) -> dict[str, Any]:
        algorithm = jwt.get_algorithm_by_name(self.algorithm)
        jwk = json.loads(algorithm.to_jwk(self.public_key))
        return {**jwk, "kid": self.kid, "alg": self.algorithm, "use": "sig"}


class KeySet:
    """The current signing key plus every key still accepted for verification."""

    def __init__(self, signing: SigningKey, retired: tuple[SigningKey, ...] = ()) -> None:
        if signing.private_key is None:
            raise ValueError("the signing key file must hold a private key")
        self.signing = signing
        #: kid -> keys, newest first. Casdoor keeps the kid (the cert name) when a
        #: cert's key pair is regenerated, so one kid can map to several keys.
        self._by_kid: dict[str, list[SigningKey]] = {}
        for key in (*reversed(retired), signing):
            self._add(key)

    def _add(self, key: SigningKey) -> None:
        keys = [k for k in self._by_kid.get(key.kid, []) if not k.same_key(key)]
        self._by_kid[key.kid] = [key, *keys][:_MAX_KEYS_PER_KID]

    @staticmethod
    def source(settings: MobileAuthSettings) -> str:
        """The effective key source ("auto" resolved)."""
        if settings.signing_key_source == "auto":
            return "file" if settings.signing_key_file else "casdoor"
        return settings.signing_key_source

    @staticmethod
    def retired_from_settings(settings: MobileAuthSettings) -> tuple[SigningKey, ...]:
        retired = []
        for path in settings.verification_key_files:
            with open(path, "rb") as handle:
                retired.append(SigningKey.from_pem(handle.read()))
        return tuple(retired)

    @classmethod
    def from_settings(cls, settings: MobileAuthSettings) -> "KeySet":
        """Key set for the "file" and "ephemeral" sources (Casdoor's is fetched async)."""
        source = cls.source(settings)
        if source == "file":
            if not settings.signing_key_file:
                raise ValueError("signing_key_source is 'file' but signing_key_file is not set")
            with open(settings.signing_key_file, "rb") as handle:
                signing = SigningKey.from_pem(handle.read())
        elif source == "ephemeral":
            logger.error(
                "auth.mobile.signing_key_source is 'ephemeral': tokens break on restart and "
                "across workers. Use the Casdoor cert or a key file in production."
            )
            signing = cls.generate()
        else:
            raise ValueError(f"key source {source!r} is loaded by MobileAuthService.ensure_keys")
        return cls(signing, cls.retired_from_settings(settings))

    def rotate(self, signing: SigningKey) -> None:
        """Sign with `signing` from now on; the previous key still verifies."""
        if signing.private_key is None:
            raise ValueError("the signing key must hold a private key")
        logger.warning("token signing key rotated: %s -> %s", self.signing.kid, signing.kid)
        self.signing = signing
        self._add(signing)

    @staticmethod
    def generate() -> SigningKey:
        private = ec.generate_private_key(ec.SECP256R1())
        public = private.public_key()
        return SigningKey(kid=_kid(public), algorithm="ES256", public_key=public, private_key=private)

    def owns(self, kid: Optional[str]) -> bool:
        return kid in self._by_kid

    def keys_for(self, kid: Optional[str]) -> list[SigningKey]:
        """Candidate verification keys for a token's `kid`, newest first."""
        return list(self._by_kid.get(kid or "", ()))

    def sign(self, claims: dict[str, Any]) -> str:
        return jwt.encode(
            claims,
            self.signing.private_key,
            algorithm=self.signing.algorithm,
            headers={"kid": self.signing.kid, "typ": "JWT"},
        )

    def jwks(self) -> dict[str, Any]:
        return {"keys": [key.jwk() for keys in self._by_kid.values() for key in keys]}
