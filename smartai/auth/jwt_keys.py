"""Signing and verification keys for the access tokens this API issues.

Tokens are signed asymmetrically, so any service can verify them from the public
JWKS (`GET /auth/.well-known/jwks.json`) without being able to mint one. Every
key carries a `kid` derived from its public key; rotating means adding the new
key as `signing_key_file` and moving the old one to `verification_key_files`
until the tokens it signed have expired.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any, Optional

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from smartai.core.settings import MobileAuthSettings

logger = logging.getLogger(__name__)

__all__ = ("KeySet", "SigningKey")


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
        self._by_kid = {key.kid: key for key in (signing, *retired)}

    @classmethod
    def from_settings(cls, settings: MobileAuthSettings) -> "KeySet":
        if settings.signing_key_file:
            with open(settings.signing_key_file, "rb") as handle:
                signing = SigningKey.from_pem(handle.read())
        else:
            logger.error(
                "auth.mobile.signing_key_file is not set: using an EPHEMERAL signing key. "
                "Tokens break on restart and across workers; configure a key in production."
            )
            signing = cls.generate()
        retired = []
        for path in settings.verification_key_files:
            with open(path, "rb") as handle:
                retired.append(SigningKey.from_pem(handle.read()))
        return cls(signing, tuple(retired))

    @staticmethod
    def generate() -> SigningKey:
        private = ec.generate_private_key(ec.SECP256R1())
        public = private.public_key()
        return SigningKey(kid=_kid(public), algorithm="ES256", public_key=public, private_key=private)

    def owns(self, kid: Optional[str]) -> bool:
        return kid in self._by_kid

    def key(self, kid: Optional[str]) -> Optional[SigningKey]:
        return self._by_kid.get(kid or "")

    def sign(self, claims: dict[str, Any]) -> str:
        return jwt.encode(
            claims,
            self.signing.private_key,
            algorithm=self.signing.algorithm,
            headers={"kid": self.signing.kid, "typ": "JWT"},
        )

    def jwks(self) -> dict[str, Any]:
        return {"keys": [key.jwk() for key in self._by_kid.values()]}
